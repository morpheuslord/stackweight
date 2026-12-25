"""Join Kubernetes objects to the cluster they run on, and add what its cloud creates.

This is a step of building the graph (:func:`stackweight.graph.build.build_graph`), so it sees
the whole stack after a scenario's changes: the cluster from Terraform next to the manifests
that run on it. For each set of objects it

1. reads objects declared through Terraform into the same attributes manifests have, and
   links them;
2. finds their cluster: the only one in the stack, the one named by a ``kubernetes_cluster``
   choice, or one made from the cloud, region and machine type given there;
3. copies autoscaler limits onto the workloads they scale;
4. adds the load balancers, addresses and disks the cloud creates;
5. says where each object's cost is (:mod:`stackweight.kubernetes.states`) and where it runs.

Which nodes the pods need is worked out later, with prices and load, in
:mod:`stackweight.kubernetes.fitting`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.catalog.activation import plain_attributes, plain_value
from stackweight.kubernetes.choice import scope_of
from stackweight.kubernetes.cloud import (
    BALANCER_TYPES,
    MAX_VOLUMES,
    CloudFacts,
    Made,
    disk_for,
    front_for,
    service_front,
)
from stackweight.kubernetes.describe import CHART_TYPES, CUSTOM, WORKLOAD_TYPES
from stackweight.kubernetes.karpenter import NODE_POOL, karpenter_groups, picks_nodes
from stackweight.kubernetes.links import KIND_TYPES, Item, link
from stackweight.kubernetes.pods import mappings
from stackweight.kubernetes.pools import (
    CLUSTER_TYPES,
    Cluster,
    find_clusters,
    known_list,
    read_node_group,
)
from stackweight.kubernetes.scheduling import fargate_profile
from stackweight.kubernetes.serverless import pod_bill
from stackweight.kubernetes.states import (
    CHOICE_TYPE,
    CLUSTER,
    COST_STATE,
    ENTRY_TYPES,
    PODS_IN_STACK,
    SERVES,
    carried,
    not_known,
    with_attributes,
)
from stackweight.kubernetes.terraform import from_terraform
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["Bound", "bind_clusters"]

_CONTROLLERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("ingress-nginx", ("nginx", "k8s.io/ingress-nginx")),
    ("nginx-ingress", ("nginx", "nginx.org/ingress-controller", "k8s.io/ingress-nginx")),
    ("traefik", ("traefik", "traefik.io/ingress-controller")),
    ("haproxy", ("haproxy", "haproxy.org/ingress-controller", "haproxy-ingress.github.io")),
    ("kong", ("kong", "ingress-controllers.konghq.com/kong")),
    ("contour", ("contour", "projectcontour.io/contour", "projectcontour.io/gateway-controller")),
    ("envoy", ("contour", "envoy", "eg", "gateway.envoyproxy.io/gatewayclass-controller")),
    ("istio", ("istio", "istio.io/ingress-controller", "istio.io/gateway-controller")),
    ("ambassador", ("ambassador",)),
    ("cilium", ("cilium", "io.cilium/gateway-controller")),
)
"""Words in a Service's name that show it fronts an ingress controller, and its classes."""

_SCALERS: Final = ("kubernetes_horizontal_pod_autoscaler", "kubernetes_scaled_object")
_COPIED: Final = (
    ("min_replicas", "min_replicas"),
    ("max_replicas", "max_replicas"),
    ("metrics", "scaling_metrics"),
)
_POD_BILLED: Final = {"aws": "fargate", "gcp": "autopilot"}


@dataclass(slots=True)
class Bound:
    """The graph's resources after joining, and what to add to its edges and gateways."""

    resources: dict[str, Resource]
    edges: list[Edge] = field(default_factory=list)
    hosts: dict[str, str] = field(default_factory=dict)
    """Workload to the resource whose network it uses: a node pool, or the cluster."""


@dataclass(slots=True)
class _Scope:
    """One set of objects and their cluster."""

    members: list[str]
    cluster: Cluster | None = None
    why: str = ""
    choice: str = ""
    facts: CloudFacts = field(
        default_factory=lambda: CloudFacts(Unknown.of("not joined"), AttrValue.unknown("not set"))
    )


def _derived(value: JSONValue) -> AttrValue:
    return AttrValue(value=value, source=Source.DERIVED)


def _value(resource: Resource, name: str) -> Any:  # noqa: ANN401
    found = resource.attributes.get(name)
    return plain_value(found) if found is not None else None


def _name(resource: Resource) -> tuple[str, str]:
    """Return the namespace and name an object has in the cluster."""
    space, name = _value(resource, "namespace"), _value(resource, "name")
    return (
        space if isinstance(space, str) else "default",
        name if isinstance(name, str) else resource.name,
    )


class _Binder:
    def __init__(
        self,
        resources: dict[str, Resource],
        edges: Iterable[Edge],
        complete: Callable[[Resource], Resource],
    ) -> None:
        self.out = Bound(resources)
        self.edges = list(edges)
        self.complete = complete
        self.scopes: dict[str, _Scope] = {}
        self.fronts: dict[str, str] = {}
        for address, resource in resources.items():
            if resource.provider == "kubernetes" and resource.mode == "managed":
                self.scopes.setdefault(scope_of(resource), _Scope([])).members.append(address)

    def run(self) -> Bound:
        for scope in self.scopes.values():
            self._read_terraform(scope)
        clusters = {c.address: c for c in find_clusters(self.out.resources, self.edges)}
        for name in sorted(self.scopes):
            scope = self.scopes[name]
            self._choose(scope, clusters)
            self._karpenter(scope)
            self._facts(scope)
            self._scale(scope)
            self._fronts(scope)
            self._disks(scope)
            self._place(scope)
        self._serve()
        return self.out

    # 1. objects from Terraform

    def _read_terraform(self, scope: _Scope) -> None:
        items: list[Item] = []
        read = False
        for address in scope.members:
            resource = from_terraform(self.out.resources[address])
            if resource is not None:
                self.out.resources[address] = resource
                read = True
            resource = self.out.resources[address]
            space, name = _name(resource)
            plain = {n: v.value for n, v in resource.attributes.items() if not v.is_unknown}
            items.append(Item(address, resource.type, space, name, plain))
        if read:
            self.out.edges += link(items)

    # 2. the cluster

    def _choose(self, scope: _Scope, clusters: dict[str, Cluster]) -> None:
        choice = next((a for a in scope.members if self.out.resources[a].type == CHOICE_TYPE), None)
        if choice is None:
            if len(clusters) == 1:
                scope.cluster = next(iter(clusters.values()))
            elif clusters:
                scope.why = f"the stack has {len(clusters)} clusters and nothing says which one"
            else:
                scope.why = "the stack has no cluster, and nothing says what its nodes are"
            return
        resource = self.out.resources[choice]
        scope.choice = f"fill in {choice}"
        named = _value(resource, "cluster")
        if isinstance(named, str):
            scope.cluster = clusters.get(named)
            if scope.cluster is None:
                scope.why = f"{named} is not a cluster of this stack"
        elif isinstance(named, Unknown):
            scope.why = named.reason_text()
        else:
            self._make_cluster(scope, resource)
        if scope.cluster is not None:
            state = carried(f"priced as {scope.cluster.address}")
        else:
            state = not_known(scope.why)
        self.out.resources[choice] = with_attributes(resource, {COST_STATE: state})

    def _karpenter(self, scope: _Scope) -> None:
        """Add the node pools whose machines Karpenter picks."""
        cluster = scope.cluster
        members = [self.out.resources[a] for a in scope.members]
        if cluster is None or not any(r.type in WORKLOAD_TYPES for r in members):
            return
        for group in karpenter_groups(cluster, self.out.resources[cluster.address], members):
            if group.address in self.out.resources:
                continue  # another directory's objects share the cluster
            made = self.complete(group)
            if made.derived_from != cluster.address:
                source = self.out.resources[str(made.derived_from)]
                state = {COST_STATE: carried(f"priced as {made.address}")}
                self.out.resources[source.address] = with_attributes(source, state)
            self.out.resources[made.address] = made
            cluster.pools.append(read_node_group(made))
            self.out.edges += [
                Edge(source=str(made.derived_from), target=made.address, kind=EdgeKind.DERIVED),
                Edge(
                    source=made.address,
                    target=cluster.address,
                    kind=EdgeKind.REFERENCE,
                    attribute="cluster_name",
                ),
            ]

    def _make_cluster(self, scope: _Scope, choice: Resource) -> None:
        """Make the cluster and node pool that a choice describes, once it is complete."""
        asked = {n: _value(choice, n) for n in ("cloud", "region", "node_type")}
        picked = any(picks_nodes(self.out.resources[a]) for a in scope.members)
        for name, value in asked.items():
            if name == "node_type" and value is None and picked:
                continue
            if not isinstance(value, str) or not value:
                scope.why = (
                    value.reason_text()
                    if isinstance(value, Unknown)
                    else f"the cluster's {name} is not set"
                )
                break
        cloud, region = asked["cloud"], choice.attributes.get("region")
        if isinstance(cloud, str) and cloud in CLUSTER_TYPES.values():
            place = region if region is not None else AttrValue.unknown(scope.why)
            scope.facts = CloudFacts(cloud, place)
        if scope.why or region is None:
            return
        node_type = asked["node_type"] if isinstance(asked["node_type"], str) else None
        made = _cluster_resources(choice, str(cloud), region, node_type)
        if made is None:
            scope.why = f"{cloud} is not a cloud whose clusters can be priced"
            return
        for resource in made:
            self.out.resources[resource.address] = self.complete(resource)
            self.out.edges.append(
                Edge(source=choice.address, target=resource.address, kind=EdgeKind.DERIVED)
            )
        mine = {r.address: self.out.resources[r.address] for r in made}
        scope.cluster = find_clusters(mine, [])[0]
        if asked["node_type"] == "fargate":
            scope.cluster.pods_only = True

    def _facts(self, scope: _Scope) -> None:
        if scope.cluster is None:
            if isinstance(scope.facts.cloud, Unknown):
                unknown = Unknown.of(scope.why)
                scope.facts = CloudFacts(unknown, AttrValue.unknown(scope.why))
            controllers = self._controllers(scope)
            scope.facts = CloudFacts(scope.facts.cloud, scope.facts.region, controllers=controllers)
            return
        cluster = scope.cluster
        resource = self.out.resources[cluster.address]
        zones = max((p.zones for p in cluster.pools), default=1)
        scope.facts = CloudFacts(
            cloud=cluster.cloud,
            region=resource.placement.region,
            zones=zones,
            subnets=self._subnets(resource, zones),
            balancer_controller=cluster.auto_mode or self._runs(scope, _is_balancer_controller),
            controllers=self._controllers(scope),
        )

    def _runs(self, scope: _Scope, test: Callable[[Resource], bool]) -> bool:
        return any(test(self.out.resources[a]) for a in scope.members)

    def _subnets(self, cluster: Resource, zones: int) -> AttrValue:
        """Return one subnet per zone: a load balancer has a node in each."""
        by_zone: dict[str, str] = {}
        for address in known_list(cluster.placement.subnet_id):
            subnet = self.out.resources.get(address)
            zone = known_list(subnet.placement.zone) if subnet is not None else []
            by_zone.setdefault(zone[0] if zone else address, address)
        if by_zone:
            chosen: list[JSONValue] = [*by_zone.values()]
            return _derived(chosen)
        reason = "the load balancer gets one node in each zone the cluster's nodes use"
        # EKS and its load balancers need subnets in two zones at least.
        names: list[JSONValue] = [f"zone-{n + 1}" for n in range(max(2, zones))]
        return AttrValue(value=names, source=Source.ASSUMED, reason=reason)

    def _controllers(self, scope: _Scope) -> dict[str, str]:
        """Return the ingress classes served through a LoadBalancer Service of the stack."""
        out: dict[str, str] = {}
        for address in scope.members:
            resource = self.out.resources[address]
            if resource.type != "kubernetes_service":
                continue
            if _value(resource, "service_type") != "LoadBalancer":
                continue
            text = f"{address} {_value(resource, 'tags')}".lower()
            for word, classes in _CONTROLLERS:
                if word in text:
                    for name in classes:
                        out.setdefault(name, address)
        return out

    # 3. autoscalers

    def _scale(self, scope: _Scope) -> None:
        by_name = {
            (self.out.resources[a].type, *_name(self.out.resources[a])): a for a in scope.members
        }
        for address in scope.members:
            scaler = self.out.resources[address]
            if scaler.type not in _SCALERS:
                continue
            space, _ = _name(scaler)
            type_ = KIND_TYPES.get(str(_value(scaler, "target_kind")), "")
            target = by_name.get((type_, space, str(_value(scaler, "target"))))
            if target is None:
                continue
            copied: dict[str, AttrValue] = {"scaled_by": _derived(address)}
            for name, there in _COPIED:
                if name in scaler.attributes:
                    copied[there] = scaler.attributes[name]
            self.out.resources[target] = with_attributes(self.out.resources[target], copied)
        for address in scope.members:
            rollout = self.out.resources[address]
            name = _value(rollout, "workload_ref")
            if rollout.type == "kubernetes_rollout" and isinstance(name, str):
                self._hand_over(
                    rollout, by_name.get(("kubernetes_deployment", _name(rollout)[0], name))
                )

    def _hand_over(self, rollout: Resource, deployment: str | None) -> None:
        """A Rollout that points at a Deployment runs its pods; the Deployment runs none."""
        if deployment is None:
            state = not_known("the Deployment whose pods it runs is not in the stack")
            self.out.resources[rollout.address] = with_attributes(rollout, {COST_STATE: state})
            return
        source = self.out.resources[deployment]
        taken = {n: v for n, v in source.attributes.items() if n not in rollout.attributes}
        self.out.resources[rollout.address] = with_attributes(rollout, taken)
        self.out.resources[deployment] = with_attributes(source, {"replicas": _derived(0)})

    # 4. what the cloud creates

    def _add(self, address: str, made: Made) -> None:
        resource = self.out.resources[address]
        self.out.resources[address] = with_attributes(resource, {COST_STATE: made.state})
        for item in made.resources:
            self.out.resources[item.address] = self.complete(item)
            self.out.edges.append(Edge(source=address, target=item.address, kind=EdgeKind.DERIVED))
        front = made.through or next(
            (r.address for r in made.resources if r.type in BALANCER_TYPES), None
        )
        if front is not None:
            self.fronts[address] = front

    def _fronts(self, scope: _Scope) -> None:
        classes = {
            _name(r)[1]: str(_value(r, "controller") or "")
            for a in scope.members
            if (r := self.out.resources[a]).type
            in ("kubernetes_ingress_class", "kubernetes_gateway_class")
        }
        groups: dict[str, str] = {}
        entries: list[str] = []
        inside = False
        shared = False
        for address in sorted(scope.members):
            resource = self.out.resources[address]
            if resource.type == "kubernetes_service":
                made = service_front(resource, scope.facts)
                if made is not None:
                    self._add(address, made)
                    entries.append(address)
                    shared = True
                    inside = inside or not made.resources
            elif resource.type in ("kubernetes_ingress", "kubernetes_gateway"):
                attribute = (
                    "ingress_class" if resource.type == "kubernetes_ingress" else "gateway_class"
                )
                name = _value(resource, attribute)
                controller = classes.get(name) if isinstance(name, str) else None
                made = front_for(resource, name, controller, scope.facts, groups)
                self._add(address, made)
                if any(r.type == "azurerm_public_ip" for r in made.resources):
                    entries.append(address)
        if scope.cluster is not None and scope.cluster.cloud == "azure":
            self._aks_balancers(scope.cluster, public=True, internal=inside and shared)
            for address in entries:
                public = f"{address}#public_ip" in self.out.resources
                name = "load_balancer" if public else "internal_load_balancer"
                self.fronts.setdefault(address, f"{scope.cluster.address}#{name}")

    def _aks_balancers(self, cluster: Cluster, *, public: bool, internal: bool) -> None:
        """AKS keeps one public load balancer for every Service and outbound traffic."""
        parent = self.out.resources[cluster.address]
        profile = mappings(cluster.attributes.get("network_profile"))
        outbound = profile[0].get("outbound_type") if profile else None
        if outbound not in (None, "loadBalancer"):
            public = False
        for wanted, suffix in ((public, "load_balancer"), (internal, "internal_load_balancer")):
            address = f"{cluster.address}#{suffix}"
            if not wanted or address in self.out.resources:
                continue
            made = Resource(
                address=address,
                provider="azure",
                type="azurerm_lb",
                name=f"{parent.name}#{suffix}",
                attributes={"sku": _derived("Standard")},
                placement=Placement(region=parent.placement.region),
                derived_from=parent.address,
                source_ref=parent.source_ref,
            )
            self.out.resources[address] = self.complete(made)
            self.out.edges.append(
                Edge(source=parent.address, target=address, kind=EdgeKind.DERIVED)
            )

    def _disks(self, scope: _Scope) -> None:
        classes: dict[str, Mapping[str, Any]] = {}
        usual: str | None = None
        volumes: dict[str, Resource] = {}
        for address in scope.members:
            resource = self.out.resources[address]
            if resource.type == "kubernetes_storage_class":
                name = _name(resource)[1]
                classes[name] = plain_attributes(resource.attributes)
                if _value(resource, "is_default") is True:
                    usual = name
            elif resource.type == "kubernetes_persistent_volume":
                volumes[_name(resource)[1]] = resource
        for address in sorted(scope.members):
            resource = self.out.resources[address]
            if resource.type == "kubernetes_persistent_volume_claim":
                self._claim(scope, resource, classes, usual, volumes)
            elif resource.type == "kubernetes_persistent_volume":
                self._volume(resource)
            elif resource.type in WORKLOAD_TYPES:
                self._templates(scope, resource, classes, usual)

    def _claim(
        self, scope: _Scope, claim: Resource, classes: Mapping[str, Mapping[str, Any]],
        usual: str | None, volumes: Mapping[str, Resource],
    ) -> None:  # fmt: skip
        bound = _value(claim, "volume_name")
        if isinstance(bound, str):
            there = f"priced as {volumes[bound].address}" if bound in volumes else None
            state = carried(there) if there else not_known(f"volume {bound} is not in the stack")
            self.out.resources[claim.address] = with_attributes(claim, {COST_STATE: state})
            return
        size = claim.attributes.get("size_gib") or AttrValue.unknown("no size")
        chosen = _value(claim, "storage_class")
        name = chosen if isinstance(chosen, str) else usual
        made = disk_for(claim, "disk", size, name, classes.get(name or "", {}), scope.facts)
        if isinstance(made, Resource):
            self._add(claim.address, Made(carried(f"priced as {made.address}"), [made]))
        else:
            self._add(claim.address, Made(made))

    def _volume(self, volume: Resource) -> None:
        driver = _value(volume, "driver")
        if driver in ("nfs", "hostPath", "local", "efs.csi.aws.com"):
            state = carried(f"{driver} storage that exists already is not billed by the cluster")
        else:
            state = not_known("a disk made outside the stack; its type is not in the manifest")
        self.out.resources[volume.address] = with_attributes(volume, {COST_STATE: state})

    def _templates(
        self, scope: _Scope, owner: Resource, classes: Mapping[str, Mapping[str, Any]],
        usual: str | None,
    ) -> None:  # fmt: skip
        """Add one disk per replica for each claim template."""
        templates = mappings(_value(owner, "volume_claims"))
        if not templates:
            return
        low, count = _value(owner, "min_replicas"), _value(owner, "replicas")
        numbers = [v for v in (low, count) if isinstance(v, int) and not isinstance(v, bool)]
        replicas = max(numbers, default=0)
        states: list[str] = []
        for template in templates:
            given = template.get("size_gib")
            size = (
                _derived(given)
                if isinstance(given, int | float)
                else AttrValue.unknown(f"the size of {template.get('name')} is not known")
            )
            chosen = template.get("storage_class")
            name = chosen if isinstance(chosen, str) else usual
            storage = classes.get(name or "", {})
            for index in range(min(replicas, MAX_VOLUMES)):
                suffix = f"{template.get('name')}[{index}]"
                made = disk_for(owner, suffix, size, name, storage, scope.facts)
                if isinstance(made, AttrValue):
                    if made.is_unknown:
                        states.append(f"{template.get('name')}: {made.reason}")
                    break
                self.out.resources[made.address] = self.complete(made)
                self.out.edges.append(
                    Edge(source=owner.address, target=made.address, kind=EdgeKind.DERIVED)
                )
        if replicas > MAX_VOLUMES:
            states.append(f"only {MAX_VOLUMES} of {replicas} volumes are priced")
        if states:
            note = AttrValue.unknown("; ".join(states))
            current = self.out.resources[owner.address]
            self.out.resources[owner.address] = with_attributes(current, {"volume_state": note})

    # 5. where everything is

    def _place(self, scope: _Scope) -> None:
        cluster = scope.cluster
        place = Placement(region=scope.facts.region)
        host: str | None = None
        if cluster is not None:
            home = self.out.resources[cluster.address]
            pools = [self.out.resources[p.address] for p in cluster.pools]
            first = pools[0] if pools else home
            place = home.placement.model_copy(
                update={"zone": first.placement.zone, "subnet_id": first.placement.subnet_id}
            )
            host = first.address
        for address in scope.members:
            resource = self.out.resources[address]
            update: dict[str, object] = {"placement": place}
            if resource.type in WORKLOAD_TYPES | CHART_TYPES | {CUSTOM}:
                added = dict(resource.attributes)
                if cluster is not None:
                    added[CLUSTER] = _derived(cluster.address)
                    self.out.edges.append(
                        Edge(
                            source=address,
                            target=cluster.address,
                            kind=EdgeKind.PLACEMENT,
                            attribute=CLUSTER,
                        )
                    )
                    if host is not None:
                        self.out.hosts[address] = host
                billed = self._billed_pods(resource, scope)
                if billed is not None:
                    self.out.hosts[address] = billed.address
                    added[COST_STATE] = carried(f"priced as {billed.address}")
                else:
                    added.setdefault(COST_STATE, self._workload_state(resource, scope))
                update["attributes"] = added
            elif resource.type == NODE_POOL and COST_STATE not in resource.attributes:
                update["attributes"] = {**resource.attributes, COST_STATE: self._no_nodes(scope)}
            self.out.resources[address] = resource.model_copy(update=update)

    @staticmethod
    def _no_nodes(scope: _Scope) -> AttrValue:
        """Say why a NodePool has no nodes to price."""
        if scope.cluster is None:
            return not_known(scope.why)
        if scope.cluster.cloud != "aws":
            return not_known(
                "which machines Karpenter picks is worked out on AWS only; name a node type with "
                "--cluster, or declare a node pool"
            )
        return carried("no pod of the stack needs a node of it")

    def _billed_pods(self, resource: Resource, scope: _Scope) -> Resource | None:
        """Add what a workload's pods are billed as where the cloud bills pods, not nodes."""
        cluster = scope.cluster
        if cluster is None or resource.type not in WORKLOAD_TYPES:
            return None
        attributes = plain_attributes(resource.attributes)
        space, labels = _name(resource)[0], attributes.get("pod_labels") or {}
        profile = fargate_profile(cluster.fargate, space, labels)
        if not cluster.pods_only and profile is None:
            return None
        if resource.type == "kubernetes_daemonset" and cluster.cloud == "aws":
            return None
        self._billed_with_workloads(cluster, profile)
        made = pod_bill(resource, attributes, cluster.cloud)
        placed = made.model_copy(update={"placement": Placement(region=scope.facts.region)})
        self.out.resources[made.address] = placed
        self.out.edges.append(
            Edge(source=resource.address, target=made.address, kind=EdgeKind.DERIVED)
        )
        return placed

    def _billed_with_workloads(self, cluster: Cluster, profile: str | None) -> None:
        """Keep the cluster or profile from asking for pods that the stack's manifests give."""
        if profile is not None:
            note = {COST_STATE: carried("its pods are priced with their workloads")}
            self.out.resources[profile] = with_attributes(self.out.resources[profile], note)
        elif cluster.cloud == "gcp":
            found = {PODS_IN_STACK: _derived(True)}
            home = self.out.resources[cluster.address]
            self.out.resources[cluster.address] = with_attributes(home, found)

    def _workload_state(self, resource: Resource, scope: _Scope) -> AttrValue:
        if resource.type in CHART_TYPES:
            chart = _value(resource, "chart")
            what = f"chart {chart}" if isinstance(chart, str) else "chart"
            return not_known(f"the {what} is not in the stack, so what it runs is not known")
        if resource.type == CUSTOM:
            kind = _value(resource, "kind")
            return not_known(f"the operator behind {kind} decides what runs for it")
        if (hole := resource.attributes.get("volume_state")) is not None:
            return not_known(f"its volumes: {hole.reason}")
        if scope.cluster is None:
            return not_known(f"the nodes it runs on are not known: {scope.choice or scope.why}")
        if scope.cluster.pods_only and scope.cluster.cloud == "aws":
            return carried("Fargate runs no DaemonSets, so it costs nothing there")
        if not scope.cluster.pools and not scope.cluster.pods_only:
            return not_known(
                f"{scope.cluster.address} has no node pool in the stack, so its nodes are not known"
            )
        return carried(f"a share of the nodes of {scope.cluster.address}")

    # 6. what answers for a name

    def _serve(self) -> None:
        """Say what stands behind each entry, for definitions that name the entry itself.

        A definition may send requests to the Ingress or the Service people know by name. The
        load is carried by the load balancer the cloud made for it, or by the pods behind it.
        """
        behind: dict[str, set[str]] = {}
        for edge in (*self.edges, *self.out.edges):
            if edge.kind is EdgeKind.NETWORK and edge.attribute in ("selector", "external_name"):
                behind.setdefault(edge.source, set()).add(edge.target)
        for address, resource in list(self.out.resources.items()):
            if resource.type not in ENTRY_TYPES or resource.mode != "managed":
                continue
            front = self.fronts.get(address)
            found = [front] if front in self.out.resources else sorted(behind.get(address, ()))
            if found:
                served: list[JSONValue] = [f for f in found if f is not None]
                self.out.resources[address] = with_attributes(resource, {SERVES: _derived(served)})


def _is_balancer_controller(resource: Resource) -> bool:
    if resource.type not in WORKLOAD_TYPES:
        return False
    images = [str(c.get("image")) for c in mappings(_value(resource, "containers"))]
    return any("aws-load-balancer-controller" in i for i in images)


def _cluster_resources(
    choice: Resource, cloud: str, region: AttrValue, node_type: str | None
) -> list[Resource] | None:
    """Return the cluster and pool that a filled-in choice stands for.

    Without a node type it has no pool of its own, because Karpenter starts the nodes.
    """
    count = _value(choice, "nodes")
    low, high = _value(choice, "min_nodes"), _value(choice, "max_nodes")
    fixed = isinstance(count, int | float)
    lowest = low if isinstance(low, int | float) else 1

    def made(suffix: str, type_: str, attributes: dict[str, JSONValue]) -> Resource:
        return Resource(
            address=f"{choice.address}#{suffix}",
            provider=cloud,  # type: ignore[arg-type]
            type=type_,
            name=f"cluster#{suffix}",
            attributes={
                k: AttrValue(value=v, source=Source.OVERRIDE) for k, v in attributes.items()
            },
            placement=Placement(region=region),
            derived_from=choice.address,
        )

    if node_type is None:
        return [made("control_plane", "aws_eks_cluster", {"name": "cluster"})]
    per_pod = node_type.lower() == _POD_BILLED.get(cloud)
    if cloud == "aws":
        out = [made("control_plane", "aws_eks_cluster", {"name": "cluster"})]
        if not per_pod:
            scaling: dict[str, JSONValue] = {"desired_size": count if fixed else lowest}
            if not fixed:
                scaling |= {"min_size": lowest, "max_size": high}
            pool: dict[str, JSONValue] = {
                "cluster_name": "cluster",
                "instance_types": [node_type],
                "scaling_config": [scaling],
                "sized_by_pods": not fixed,
            }
            out.append(made("nodes", "aws_eks_node_group", pool))
        return out
    if cloud == "azure":
        block: dict[str, JSONValue] = {"name": "nodes", "vm_size": node_type}
        block["node_count"] = count if fixed else lowest
        if not fixed:
            block |= {"auto_scaling_enabled": True, "min_count": lowest, "max_count": high}
        return [made("nodes", "azurerm_kubernetes_cluster", {"default_node_pool": [block]})]
    if cloud == "gcp":
        place = region.value if isinstance(region.value, str) else None
        head: dict[str, JSONValue] = {"name": "cluster", "location": place}
        head["enable_autopilot"] = per_pod
        out = [
            made(
                "control_plane",
                "google_container_cluster",
                head if per_pod else head | {"remove_default_node_pool": True},
            )
        ]
        if not per_pod:
            google: dict[str, JSONValue] = {
                "cluster": "cluster",
                "location": place,
                "node_config": [{"machine_type": node_type}],
            }
            if fixed:
                google["node_count"] = count / 3
            else:
                google["node_count"] = lowest / 3
                google["autoscaling"] = [{"total_min_node_count": lowest}]
                if isinstance(high, int | float):
                    google["autoscaling"] = [
                        {"total_min_node_count": lowest, "total_max_node_count": high}
                    ]
            out.append(made("nodes", "google_container_node_pool", google))
        return out
    return None


def bind_clusters(
    resources: dict[str, Resource],
    edges: Iterable[Edge],
    complete: Callable[[Resource], Resource],
) -> Bound | None:
    """Join every Kubernetes object to its cluster; see the module docstring.

    Args:
        resources: The graph's resources by address, with defaults applied.
        edges: The edges so far.
        complete: Applies the catalog's defaults to a resource added here.

    Returns:
        The resources, extra edges and hosts, or ``None`` when nothing is Kubernetes.
    """
    if not any(r.provider == "kubernetes" and r.mode == "managed" for r in resources.values()):
        return None
    return _Binder(dict(resources), edges, complete).run()
