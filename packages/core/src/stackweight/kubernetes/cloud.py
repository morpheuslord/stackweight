"""What a cloud creates for Kubernetes objects: load balancers, addresses and disks.

Nothing in the stack declares these resources, but they are on the bill. Each becomes a
derived resource of the cloud's own type (an ``aws_lb``, an ``azurerm_managed_disk``) that the
catalog prices like any other. Which one a cloud creates follows its documentation; where
that depends on something the stack does not show, the attribute is unknown or marked as
assumed with the reason.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.catalog.activation import plain_value
from stackweight.kubernetes.pods import mapping, mappings
from stackweight.kubernetes.services import OWN_HARDWARE, SELF_MANAGED
from stackweight.kubernetes.states import carried, not_known
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = [
    "BALANCER_TYPES",
    "MAX_VOLUMES",
    "CloudFacts",
    "Made",
    "disk_for",
    "front_for",
    "service_front",
]

BALANCER_TYPES: Final = frozenset({"aws_elb", "aws_lb", "google_compute_forwarding_rule"})
"""What a cloud makes to take the traffic of one entry. AKS shares one for the cluster."""

MAX_VOLUMES: Final = 200
"""Most volumes drawn for one workload; more are left out with a reason."""

_NLB_CLASSES: Final = frozenset({"service.k8s.aws/nlb", "eks.amazonaws.com/nlb"})
_ALB: Final = frozenset({"alb", "ingress.k8s.aws/alb", "eks.amazonaws.com/alb"})
_GCE: Final = frozenset({"gce", "gce-internal", "k8s.io/ingress-gce"})
_AKS_ROUTING: Final = "webapprouting.kubernetes.azure.com"
_NODE_DISKS: Final = (
    "rancher.io/local-path",
    "kubernetes.io/no-provisioner",
    "k8s.io/minikube-hostpath",
    "docker.io/hostpath",
    "openebs.io/local",
    "microk8s.io/hostpath",
)
_POOLED_DISKS: Final = ("driver.longhorn.io", ".csi.ceph.com", "openebs.io/provisioner-iscsi")
"""Storage that a cluster builds from its own nodes' disks: Longhorn, Rook and OpenEBS."""
_AWS_LB_DOCS: Final = "EKS makes a Classic Load Balancer unless the Service asks for another"


@dataclass(frozen=True, slots=True)
class CloudFacts:
    """What decides which resources a cluster's cloud creates.

    Attributes:
        cloud: The cloud, unknown with a reason until someone says.
        region: The cluster's region.
        zones: How many zones its nodes use.
        subnets: One subnet per zone, for the load balancers' nodes.
        balancer_controller: Whether the AWS Load Balancer Controller or Auto Mode runs.
        controllers: Ingress classes that a controller in the stack serves, with the address
            of the Service that fronts it.
        service: Who runs the cluster: ``eks``, ``aks``, ``gke`` or ``self-managed``.
        distribution: How a self-managed cluster was installed, when that is known.
        own_balancer: Whether MetalLB or the like answers load balancer Services.
        cloud_controller: Whether the cloud's controller makes them in a self-managed cluster.
    """

    cloud: str | Unknown
    region: AttrValue
    zones: int = 1
    subnets: AttrValue = field(default_factory=lambda: AttrValue.unknown("subnets not known"))
    balancer_controller: bool = False
    controllers: Mapping[str, str] = field(default_factory=dict)
    service: str = ""
    distribution: str | None = None
    own_balancer: bool = False
    cloud_controller: bool = False

    @property
    def is_self_managed(self) -> bool:
        """Whether nobody but the person runs the cluster."""
        return self.service == SELF_MANAGED


@dataclass(slots=True)
class Made:
    """What the cloud makes for one object.

    Attributes:
        state: The object's own cost state.
        resources: The resources the cloud creates, ready to price.
        through: The load balancer, or the controller's Service, that another object made and
            this one shares.
    """

    state: AttrValue
    resources: list[Resource] = field(default_factory=list)
    through: str | None = None


def _attr(resource: Resource, name: str) -> Any:  # noqa: ANN401
    value = resource.attributes.get(name)
    return plain_value(value) if value is not None else None


def _set(value: JSONValue) -> AttrValue:
    return AttrValue(value=value, source=Source.DERIVED)


def _assume(value: JSONValue, reason: str) -> AttrValue:
    return AttrValue(value=value, source=Source.ASSUMED, reason=reason)


def _derived(
    parent: Resource, suffix: str, provider: str, type_: str, attributes: dict[str, AttrValue],
    facts: CloudFacts, *, subnets: bool = False,
) -> Resource:  # fmt: skip
    placement = Placement(region=facts.region)
    if subnets:
        placement.subnet_id = facts.subnets
    return Resource(
        address=f"{parent.address}#{suffix}",
        provider=provider,  # type: ignore[arg-type]
        type=type_,
        name=f"{parent.name}#{suffix}",
        attributes=attributes,
        placement=placement,
        derived_from=parent.address,
        source_ref=parent.source_ref,
    )


def _yes(value: object) -> bool:
    return str(value).lower() == "true"


def _behind(resource: Resource) -> AttrValue:
    return carried(f"priced as {resource.address}")


def _aws_service(service: Resource, facts: CloudFacts) -> Made:
    notes = mapping(_attr(service, "annotations"))
    kind = notes.get("service.beta.kubernetes.io/aws-load-balancer-type")
    chosen = _attr(service, "load_balancer_class") in _NLB_CLASSES
    scheme = notes.get("service.beta.kubernetes.io/aws-load-balancer-scheme")
    inside = _yes(notes.get("service.beta.kubernetes.io/aws-load-balancer-internal"))
    by_controller = facts.balancer_controller or chosen or kind in ("external", "nlb-ip")
    if by_controller or kind == "nlb":
        # The controller makes internal load balancers unless told otherwise; the older cloud
        # provider, which also answers to "nlb", makes public ones unless told otherwise.
        public = scheme == "internet-facing" if scheme else not (inside or by_controller)
        attributes = {
            "load_balancer_type": _set("network"),
            "internal": _set(not public),
            "name": _set(service.name),
        }
        made = _derived(
            service, "load_balancer", "aws", "aws_lb", attributes, facts, subnets=public
        )
    else:
        attributes = {
            "name": _assume(service.name, _AWS_LB_DOCS),
            "internal": _set(inside),
        }
        made = _derived(service, "load_balancer", "aws", "aws_elb", attributes, facts, subnets=True)
    return Made(_behind(made), [made])


def _azure_service(service: Resource, facts: CloudFacts) -> Made:
    """AKS adds a frontend with its own address to the cluster's one load balancer."""
    notes = mapping(_attr(service, "annotations"))
    if _yes(notes.get("service.beta.kubernetes.io/azure-load-balancer-internal")):
        return Made(carried("uses the cluster's internal load balancer"))
    attributes = {
        "sku": _set("Standard"),
        "allocation_method": _set("Static"),
        "name": _set(service.name),
    }
    made = _derived(service, "public_ip", "azure", "azurerm_public_ip", attributes, facts)
    return Made(_behind(made), [made])


def _google_rule(parent: Resource, suffix: str, facts: CloudFacts, *, public: bool) -> Resource:
    attributes = {
        "load_balancing_scheme": _set("EXTERNAL" if public else "INTERNAL"),
        "name": _set(parent.name),
    }
    return _derived(parent, suffix, "gcp", "google_compute_forwarding_rule", attributes, facts)


def _self_managed_service(facts: CloudFacts) -> AttrValue | None:
    """Return what a load balancer Service costs without a cloud's own cluster service.

    ``None`` when the cloud's controller runs in the cluster and makes the balancer, as the
    managed services do.
    """
    if facts.own_balancer:
        return carried("answered by the cluster's own nodes, through the balancer in the stack")
    if facts.distribution == "k3s" and not facts.cloud_controller:
        return carried("answered by the nodes, through the service balancer of k3s")
    if facts.cloud == OWN_HARDWARE:
        return carried("on hardware of your own; no provider bills an address or a balancer")
    if facts.cloud_controller:
        return None
    return not_known(
        "a self-managed cluster has no load balancer of its own; run the cloud's controller "
        "manager or MetalLB, and add it to the stack"
    )


def service_front(service: Resource, facts: CloudFacts) -> Made | None:
    """Return what a Service of type LoadBalancer makes; ``None`` for the other types."""
    kind = _attr(service, "service_type")
    if isinstance(kind, Unknown):
        return Made(not_known(kind.reason_text()))
    if kind != "LoadBalancer":
        return None
    if isinstance(facts.cloud, Unknown):
        return Made(not_known(facts.cloud.reason_text()))
    if facts.is_self_managed and (state := _self_managed_service(facts)) is not None:
        return Made(state)
    if facts.cloud == "aws":
        return _aws_service(service, facts)
    if facts.cloud == "azure":
        return _azure_service(service, facts)
    notes = mapping(_attr(service, "annotations"))
    inside = (
        notes.get("networking.gke.io/load-balancer-type")
        or notes.get("cloud.google.com/load-balancer-type")
        or ""
    )
    made = _google_rule(service, "load_balancer", facts, public=str(inside).lower() != "internal")
    return Made(_behind(made), [made])


def _aws_front(entry: Resource, facts: CloudFacts, groups: dict[str, str]) -> Made:
    notes = mapping(_attr(entry, "annotations"))
    group = notes.get("alb.ingress.kubernetes.io/group.name")
    if isinstance(group, str) and group in groups:
        shared = carried(f"shares the load balancer priced as {groups[group]}")
        return Made(shared, through=groups[group])
    public = notes.get("alb.ingress.kubernetes.io/scheme") == "internet-facing"
    attributes = {
        "load_balancer_type": _set("application"),
        "internal": _set(not public),
        "name": _set(entry.name),
    }
    made = _derived(entry, "load_balancer", "aws", "aws_lb", attributes, facts, subnets=public)
    if isinstance(group, str):
        groups[group] = made.address
    return Made(_behind(made), [made])


def _google_front(entry: Resource, facts: CloudFacts, *, inside: bool, ports: int) -> Made:
    """A Google Cloud load balancer bills one forwarding rule per port it listens on."""
    names = ["load_balancer", "load_balancer_https"][: max(1, ports)]
    made = [_google_rule(entry, name, facts, public=not inside) for name in names]
    return Made(_behind(made[0]), made)


def front_for(
    entry: Resource, class_name: object, controller: str | None, facts: CloudFacts,
    groups: dict[str, str],
) -> Made:  # fmt: skip
    """Return what an Ingress or Gateway makes.

    Args:
        entry: The Ingress or Gateway.
        class_name: Its class, ``None`` when it names none.
        controller: The controller of the class, when the stack declares the class.
        facts: The cluster's cloud.
        groups: Load balancers that Ingresses share by group name; filled as they are made.
    """
    if isinstance(class_name, Unknown):
        return Made(not_known(class_name.reason_text()))
    name = str(class_name) if class_name else ""
    known = {name, controller or ""}
    front = facts.controllers.get(name) or facts.controllers.get(controller or "")
    if front is not None and not known & (_ALB | _GCE):
        return Made(carried(f"served through {front}"), through=front)
    if isinstance(facts.cloud, Unknown):
        return Made(not_known(facts.cloud.reason_text()))
    if facts.distribution == "k3s" and known <= {"", "traefik"}:
        return Made(carried("served by the Traefik that k3s runs on its nodes"))
    gateway = entry.type == "kubernetes_gateway"
    if facts.cloud == "aws" and (known & _ALB or name.startswith("amazon-alb")):
        return _aws_front(entry, facts, groups)
    if facts.cloud == "gcp" and (
        known & _GCE or name.startswith("gke-l7") or (not name and not facts.is_self_managed)
    ):
        listeners = len(mappings(_attr(entry, "listeners"))) if gateway else 0
        ports = min(2, listeners) if gateway else (2 if _attr(entry, "tls") else 1)
        return _google_front(entry, facts, inside="internal" in name or "rilb" in name, ports=ports)
    if facts.cloud == "azure" and _AKS_ROUTING in known:
        attributes = {"sku": _set("Standard"), "allocation_method": _set("Static")}
        made = _derived(entry, "public_ip", "azure", "azurerm_public_ip", attributes, facts)
        return Made(_behind(made), [made])
    what = f"class {name}" if name else "no class"
    return Made(
        not_known(
            f"it has {what}, whose controller is not in the stack; what that controller and its "
            "load balancer cost is not counted"
        )
    )


def _parameter(parameters: Mapping[str, Any], *names: str) -> str | None:
    lowered = {str(k).lower(): v for k, v in parameters.items()}
    return next((str(lowered[n]) for n in names if n in lowered), None)


def _aws_disk(
    size: AttrValue, name: str | None, storage: Mapping[str, Any]
) -> tuple[str, dict[str, AttrValue]] | AttrValue:
    provisioner = str(storage.get("provisioner") or "")
    parameters = mapping(storage.get("parameters"))
    attributes = {"size": size}
    if provisioner == "efs.csi.aws.com":
        return carried("stored in an EFS file system, which bills what it holds, not this claim")
    if storage and "ebs" not in provisioner:
        return not_known(f"volumes of {provisioner or 'its storage class'} have no published price")
    if storage:
        older = provisioner == "kubernetes.io/aws-ebs"
        attributes["type"] = _set(_parameter(parameters, "type") or ("gp2" if older else "gp3"))
        for key in ("iops", "throughput"):
            given = _parameter(parameters, key)
            if given is not None and given.isdigit():
                attributes[key] = _set(int(given))
    elif name in ("gp2", "gp3"):
        attributes["type"] = _set(name)
    elif name:
        return not_known(f"storage class {name} is not in the stack, so its disk type is not known")
    else:
        reason = "the claim names no storage class and EKS sets no default one; gp3 assumed"
        attributes["type"] = _assume("gp3", reason)
    return "aws_ebs_volume", attributes


def _azure_disk(
    size: AttrValue, name: str | None, storage: Mapping[str, Any], zones: int
) -> tuple[str, dict[str, AttrValue]] | AttrValue:
    provisioner = str(storage.get("provisioner") or "")
    parameters = mapping(storage.get("parameters"))
    copies = "ZRS" if zones > 1 else "LRS"  # AKS 1.29 and later, for its built-in classes
    builtin = {
        "": f"StandardSSD_{copies}",
        "default": f"StandardSSD_{copies}",
        "managed": f"StandardSSD_{copies}",
        "managed-csi": f"StandardSSD_{copies}",
        "managed-premium": f"Premium_{copies}",
        "managed-csi-premium": f"Premium_{copies}",
    }
    if storage and "disk" in provisioner:
        given = _parameter(parameters, "skuname", "storageaccounttype")
        sku = given or "StandardSSD_LRS"
    elif not storage and (name or "") in builtin:
        sku = builtin[name or ""]
    elif "file" in provisioner or (name or "").startswith("azurefile"):
        return not_known("Azure Files bills by what the share holds; give it as a storage account")
    else:
        what = provisioner or f"storage class {name}, which is not in the stack,"
        return not_known(f"the disk type of {what} is not known")
    return "azurerm_managed_disk", {"disk_size_gb": size, "storage_account_type": _set(sku)}


def _google_disk(
    size: AttrValue, name: str | None, storage: Mapping[str, Any]
) -> tuple[str, dict[str, AttrValue]] | AttrValue:
    provisioner = str(storage.get("provisioner") or "")
    builtin = {
        "": "pd-balanced",
        "standard-rwo": "pd-balanced",
        "premium-rwo": "pd-ssd",
        "standard": "pd-standard",
    }
    if storage and ("pd.csi" in provisioner or "gce-pd" in provisioner):
        kind = _parameter(mapping(storage.get("parameters")), "type") or "pd-standard"
    elif not storage and (name or "") in builtin:
        kind = builtin[name or ""]
    else:
        what = provisioner or f"storage class {name}, which is not in the stack,"
        return not_known(f"the disk type of {what} is not known")
    if kind.startswith("hyperdisk"):
        return not_known(f"{kind} also bills provisioned performance, which is not covered yet")
    return "google_compute_disk", {"size": size, "type": _set(kind)}


def _whole(size: AttrValue) -> AttrValue:
    """Return a claim's size as the disk that is made for it: clouds sell whole GiB only."""
    asked = size.value
    if isinstance(asked, bool) or not isinstance(asked, int | float):
        return size
    return size.model_copy(update={"value": math.ceil(asked - 1e-6)})


def disk_for(
    owner: Resource, suffix: str, size: AttrValue, name: str | None,
    storage: Mapping[str, Any], facts: CloudFacts,
) -> Resource | AttrValue:  # fmt: skip
    """Return the disk behind a volume claim, or the cost state of a claim without one.

    Args:
        owner: The claim, or the workload whose template makes it.
        suffix: The derived address's suffix.
        size: The size asked for, in GiB; the drivers round it up to a whole number.
        name: The storage class the claim names.
        storage: That class's attributes (``provisioner`` and ``parameters``), empty when the
            stack does not declare it.
        facts: The cluster's cloud.
    """
    provisioner = str(storage.get("provisioner") or "")
    if provisioner in _NODE_DISKS:
        return carried("kept on the node's own disk")
    if provisioner.endswith(_POOLED_DISKS):
        return carried("kept on the disks of the nodes, which are priced with them")
    if isinstance(facts.cloud, Unknown):
        return not_known(facts.cloud.reason_text())
    if facts.cloud == OWN_HARDWARE:
        return carried("kept on hardware of your own")
    if facts.is_self_managed and not storage:
        if facts.distribution == "k3s" and name in (None, "local-path"):
            return carried("kept on the node's own disk, by the storage class of k3s")
        what = f"storage class {name}" if name else "a default storage class"
        return not_known(f"a self-managed cluster brings no disks; {what} is not in the stack")
    size = _whole(size)
    if facts.cloud == "aws":
        found = _aws_disk(size, name, storage)
    elif facts.cloud == "azure":
        found = _azure_disk(size, name, storage, facts.zones)
    else:
        found = _google_disk(size, name, storage)
    if isinstance(found, AttrValue):
        return found
    type_, attributes = found
    return _derived(owner, suffix, facts.cloud, type_, attributes, facts)
