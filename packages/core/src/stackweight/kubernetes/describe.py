"""Turn one Kubernetes object into a resource type and plain attributes.

Types are the names of Terraform's ``kubernetes`` provider where it has one, so a stack reads
the same whether manifests or Terraform declared it. Attributes are flat and in fixed units
(cores and GiB), which is what sizing and pricing read. What an object keeps secret is never
kept here: a Secret gives its name and nothing else, and settings give only host names.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.kubernetes.hosts import hosts_in
from stackweight.kubernetes.knative import KNATIVE, autoscaler_settings, knative_service
from stackweight.kubernetes.pods import (
    ContainerDefaults,
    Facts,
    as_list,
    describe_claim,
    describe_pod,
    mapping,
    mappings,
    text_map,
)
from stackweight.kubernetes.quantities import cores, gibibytes, parse_quantity, seconds
from stackweight.kubernetes.routes import (
    describe_destination,
    describe_flagger,
    describe_split,
    describe_virtual_service,
    rollout_strategy,
    route_rules,
)
from stackweight.kubernetes.scalers import (
    autoscaler,
    http_scaled_object,
    interceptor_route,
    scaled_job,
    scaled_object,
    vertical_autoscaler,
)
from stackweight.models.values import JSONValue, Unknown

__all__ = [
    "CHART_TYPES",
    "CUSTOM",
    "OBJECT_TYPES",
    "WORKLOAD_TYPES",
    "describe_object",
    "is_configuration",
    "limit_defaults",
    "resource_type",
]

CUSTOM: Final = "kubernetes_custom_resource"
"""The type of an object whose meaning only its operator knows."""

CHART_TYPES: Final = frozenset({"helm_chart", "helm_release"})
"""Charts whose templates are not in the stack."""

_TYPES: Final[Mapping[tuple[str, str], str]] = {
    ("kubeadm.k8s.io", "ClusterConfiguration"): "kubernetes_kubeadm_configuration",
    ("kubeadm.k8s.io", "InitConfiguration"): "kubernetes_kubeadm_configuration",
    ("kubeadm.k8s.io", "JoinConfiguration"): "kubernetes_kubeadm_configuration",
    ("metallb.io", "IPAddressPool"): "kubernetes_address_pool",
    ("metallb.io", "L2Advertisement"): "kubernetes_address_pool",
    ("metallb.io", "BGPAdvertisement"): "kubernetes_address_pool",
    ("apps", "Deployment"): "kubernetes_deployment",
    ("apps", "StatefulSet"): "kubernetes_stateful_set",
    ("apps", "DaemonSet"): "kubernetes_daemonset",
    ("apps", "ReplicaSet"): "kubernetes_replica_set",
    ("argoproj.io", "Rollout"): "kubernetes_rollout",
    ("serving.knative.dev", "Service"): KNATIVE,
    ("batch", "Job"): "kubernetes_job",
    ("batch", "CronJob"): "kubernetes_cron_job",
    ("", "Pod"): "kubernetes_pod",
    ("", "ReplicationController"): "kubernetes_replication_controller",
    ("", "Service"): "kubernetes_service",
    ("", "ConfigMap"): "kubernetes_config_map",
    ("", "Secret"): "kubernetes_secret",
    ("", "Namespace"): "kubernetes_namespace",
    ("", "ServiceAccount"): "kubernetes_service_account",
    ("", "PersistentVolumeClaim"): "kubernetes_persistent_volume_claim",
    ("", "PersistentVolume"): "kubernetes_persistent_volume",
    ("", "LimitRange"): "kubernetes_limit_range",
    ("", "ResourceQuota"): "kubernetes_resource_quota",
    ("", "Endpoints"): "kubernetes_endpoints",
    ("discovery.k8s.io", "EndpointSlice"): "kubernetes_endpoint_slice",
    ("storage.k8s.io", "StorageClass"): "kubernetes_storage_class",
    ("networking.k8s.io", "Ingress"): "kubernetes_ingress",
    ("networking.k8s.io", "IngressClass"): "kubernetes_ingress_class",
    ("networking.k8s.io", "NetworkPolicy"): "kubernetes_network_policy",
    ("autoscaling", "HorizontalPodAutoscaler"): "kubernetes_horizontal_pod_autoscaler",
    ("policy", "PodDisruptionBudget"): "kubernetes_pod_disruption_budget",
    ("scheduling.k8s.io", "PriorityClass"): "kubernetes_priority_class",
    ("node.k8s.io", "RuntimeClass"): "kubernetes_runtime_class",
    ("rbac.authorization.k8s.io", "Role"): "kubernetes_role",
    ("rbac.authorization.k8s.io", "RoleBinding"): "kubernetes_role_binding",
    ("rbac.authorization.k8s.io", "ClusterRole"): "kubernetes_cluster_role",
    ("rbac.authorization.k8s.io", "ClusterRoleBinding"): "kubernetes_cluster_role_binding",
    ("gateway.networking.k8s.io", "Gateway"): "kubernetes_gateway",
    ("gateway.networking.k8s.io", "GatewayClass"): "kubernetes_gateway_class",
    ("gateway.networking.k8s.io", "HTTPRoute"): "kubernetes_http_route",
    ("gateway.networking.k8s.io", "GRPCRoute"): "kubernetes_http_route",
    ("gateway.networking.k8s.io", "TCPRoute"): "kubernetes_http_route",
    ("gateway.networking.k8s.io", "TLSRoute"): "kubernetes_http_route",
    ("policy.linkerd.io", "HTTPRoute"): "kubernetes_http_route",
    ("networking.istio.io", "VirtualService"): "kubernetes_virtual_service",
    ("networking.istio.io", "DestinationRule"): "kubernetes_destination_rule",
    ("split.smi-spec.io", "TrafficSplit"): "kubernetes_traffic_split",
    ("flagger.app", "Canary"): "kubernetes_canary",
    ("helm.sh", "Chart"): "helm_chart",
    ("autoscaling.k8s.io", "VerticalPodAutoscaler"): "kubernetes_vertical_pod_autoscaler",
    ("keda.sh", "ScaledObject"): "kubernetes_scaled_object",
    ("keda.sh", "ScaledJob"): "kubernetes_scaled_job",
    ("http.keda.sh", "HTTPScaledObject"): "kubernetes_http_scaled_object",
    ("http.keda.sh", "InterceptorRoute"): "kubernetes_interceptor_route",
    ("autoscaling.openshift.io", "MachineAutoscaler"): "kubernetes_machine_autoscaler",
    ("karpenter.sh", "NodePool"): "kubernetes_node_pool",
    ("eks.amazonaws.com", "NodeClass"): "kubernetes_node_class",
    ("karpenter.k8s.aws", "EC2NodeClass"): "kubernetes_node_class",
    ("karpenter.azure.com", "AKSNodeClass"): "kubernetes_node_class",
}

OBJECT_TYPES: Final = frozenset({*_TYPES.values(), CUSTOM}) | CHART_TYPES
"""Every type the parser gives an object. They have no cost model: nodes and pods carry it."""

_OLD_GROUPS: Final = {
    ("extensions", "Deployment"): "apps",
    ("extensions", "DaemonSet"): "apps",
    ("extensions", "ReplicaSet"): "apps",
    ("extensions", "Ingress"): "networking.k8s.io",
    ("extensions", "NetworkPolicy"): "networking.k8s.io",
}
"""Groups an object lived in before it moved to the one in :data:`_TYPES`."""

_CONFIGURATION_GROUPS: Final = frozenset(
    {
        "admissionregistration.k8s.io",
        "apiextensions.k8s.io",
        "apiregistration.k8s.io",
        "autoscaling.k8s.io",
        "bitnami.com",
        "certificates.k8s.io",
        "cert-manager.io",
        "acme.cert-manager.io",
        "cilium.io",
        "coordination.k8s.io",
        "crd.projectcalico.org",
        "elbv2.k8s.aws",
        "eks.amazonaws.com",
        "external-secrets.io",
        "externaldns.k8s.io",
        "flowcontrol.apiserver.k8s.io",
        "getambassador.io",
        "generators.external-secrets.io",
        "cloud.google.com",
        "networking.gke.io",
        "monitoring.googleapis.com",
        "gatekeeper.sh",
        "constraints.gatekeeper.sh",
        "templates.gatekeeper.sh",
        "image.toolkit.fluxcd.io",
        "notification.toolkit.fluxcd.io",
        "source.toolkit.fluxcd.io",
        "networking.istio.io",
        "security.istio.io",
        "telemetry.istio.io",
        "extensions.istio.io",
        "kyverno.io",
        "policies.kyverno.io",
        "linkerd.io",
        "policy.linkerd.io",
        "metrics.k8s.io",
        "projectcontour.io",
        "reloader.stakater.com",
        "secrets-store.csi.x-k8s.io",
        "snapshot.storage.k8s.io",
        "storage.k8s.io",
        "traefik.io",
        "traefik.containo.us",
        "resource.k8s.io",
        "wgpolicyk8s.io",
        "configuration.konghq.com",
        "gateway.envoyproxy.io",
        "gateway.networking.k8s.io",
        "policy",
        "settings.k8s.io",
        "events.k8s.io",
        "authentication.k8s.io",
        "authorization.k8s.io",
        "scheduling.volcano.sh",
    }
)
"""API groups whose objects only configure something that is counted elsewhere."""

_CONFIGURATION_KINDS: Final = frozenset(
    {
        ("keda.sh", "TriggerAuthentication"),
        ("keda.sh", "ClusterTriggerAuthentication"),
        ("monitoring.coreos.com", "ServiceMonitor"),
        ("monitoring.coreos.com", "PodMonitor"),
        ("monitoring.coreos.com", "PrometheusRule"),
        ("monitoring.coreos.com", "Probe"),
        ("monitoring.coreos.com", "ScrapeConfig"),
        ("monitoring.coreos.com", "AlertmanagerConfig"),
        ("karpenter.sh", "NodeClaim"),
        ("argoproj.io", "AppProject"),
        ("argoproj.io", "AnalysisTemplate"),
        ("argoproj.io", "ClusterAnalysisTemplate"),
        ("", "Event"),
        ("", "PodTemplate"),
        ("", "Binding"),
        ("", "ComponentStatus"),
    }
)

_KEPT_ANNOTATIONS: Final = (
    "alb.ingress.kubernetes.io/",
    "nginx.ingress.kubernetes.io/",
    "service.beta.kubernetes.io/",
    "networking.gke.io/",
    "cloud.google.com/",
    "eks.amazonaws.com/",
    "azure.workload.identity/",
    "iam.gke.io/",
    "metallb.io/",
    "metallb.universe.tf/",
    "kube-vip.io/",
    "kubernetes.io/ingress.",
    "gateway.networking.k8s.io/",
    "storageclass.kubernetes.io/",
    "ingressclass.kubernetes.io/",
    "volume.beta.kubernetes.io/storage-class",
)
"""Annotations that decide or show what a cloud creates; the others are not kept."""

_POD_PATHS: Final[Mapping[str, tuple[str, ...]]] = {
    "kubernetes_deployment": ("spec", "template"),
    "kubernetes_stateful_set": ("spec", "template"),
    "kubernetes_daemonset": ("spec", "template"),
    "kubernetes_replica_set": ("spec", "template"),
    "kubernetes_replication_controller": ("spec", "template"),
    "kubernetes_rollout": ("spec", "template"),
    KNATIVE: ("spec", "template"),
    "kubernetes_job": ("spec", "template"),
    "kubernetes_scaled_job": ("spec", "jobTargetRef", "template"),
    "kubernetes_cron_job": ("spec", "jobTemplate", "spec", "template"),
    "kubernetes_pod": (),
}
WORKLOAD_TYPES: Final = frozenset(_POD_PATHS)
"""Types that run pods."""

_SHOWS_CLUSTER: Final = frozenset({"kubernetes_address_pool", "kubernetes_kubeadm_configuration"})
"""Objects that only a cluster of one's own has; they carry no cost."""

_REPLICATED: Final = frozenset(
    {
        "kubernetes_deployment",
        "kubernetes_stateful_set",
        "kubernetes_replica_set",
        "kubernetes_replication_controller",
        "kubernetes_rollout",
    }
)


def resource_type(group: str, kind: str) -> str:
    """Return the resource type of a kind; :data:`CUSTOM` for one that is not known."""
    group = _OLD_GROUPS.get((group, kind), group)
    return _TYPES.get((group, kind), CUSTOM)


def is_configuration(group: str, kind: str) -> bool:
    """Whether an object of no known type only configures things and runs nothing."""
    if (group, kind) in _CONFIGURATION_KINDS:
        return True
    return group in _CONFIGURATION_GROUPS or group.endswith((".crossplane.io", ".istio.io"))


def limit_defaults(spec: Mapping[str, Any]) -> ContainerDefaults:
    """Return what a LimitRange gives containers that leave their amounts out.

    The API fills in what the rule doesn't say: the default limit is the largest allowed one,
    and the default request is the default limit, or the smallest allowed request without one
    (https://kubernetes.io/docs/concepts/policy/limit-range/).
    """
    for item in mappings(spec.get("limits")):
        if item.get("type") != "Container":
            continue
        limits = {**mapping(item.get("max")), **mapping(item.get("default"))}
        asked = {**mapping(item.get("min")), **limits, **mapping(item.get("defaultRequest"))}
        return ContainerDefaults(
            cpu_request=cores(asked.get("cpu")),
            memory_request=gibibytes(asked.get("memory")),
            cpu_limit=cores(limits.get("cpu")),
            memory_limit=gibibytes(limits.get("memory")),
        )
    return ContainerDefaults()


def _at(value: object, *path: str) -> Mapping[str, Any]:
    for key in path:
        value = mapping(value).get(key)
    return mapping(value)


def describe_object(
    type_: str, data: Mapping[str, Any], defaults: ContainerDefaults | None = None
) -> Facts:
    """Return the attributes of an object of ``type_``.

    Args:
        type_: The type from :func:`resource_type`.
        data: The object, as the API writes it.
        defaults: The LimitRange defaults of its namespace, for objects that run pods.
    """
    metadata = mapping(data.get("metadata"))
    labels = text_map(metadata.get("labels"))
    out: Facts = {}
    if type_ in _POD_PATHS:
        out.update(_workload(type_, data, defaults))
        # A selector by label should find the workload by its pods' labels too.
        pod_labels = out.get("pod_labels")
        labels = {**(pod_labels if isinstance(pod_labels, dict) else {}), **labels}
    elif (describe := _DESCRIBE.get(type_)) is not None:
        out.update(describe(data))
    elif type_ in _SHOWS_CLUSTER:
        out["api_group"] = str(data.get("apiVersion") or "").partition("/")[0]
    if labels:
        out["tags"] = labels
    kept: dict[str, JSONValue] = {
        k: v
        for k, v in text_map(metadata.get("annotations")).items()
        if k.startswith(_KEPT_ANNOTATIONS)
    }
    if kept:
        out["annotations"] = kept
    return out


def _count(value: object, default: int) -> tuple[int | Unknown, bool]:
    """Return a whole number and whether it is the default; unknown when it is not a number."""
    if value is None:
        return default, True
    if isinstance(value, Unknown):
        return value, False
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return Unknown.of(f"{value!r} is not a number of pods"[:200]), False
    return int(value), False


def _mesh(annotations: Mapping[str, JSONValue], labels: Mapping[str, JSONValue]) -> str | None:
    """Return the mesh whose proxy a pod asks for, by its annotations and labels."""
    if annotations.get("linkerd.io/inject") in ("enabled", "ingress"):
        return "linkerd"
    asked = labels.get("sidecar.istio.io/inject", annotations.get("sidecar.istio.io/inject"))
    if str(asked).lower() == "true" or "istio.io/rev" in labels:
        return "istio"
    return None


_FLAGS: Final = (
    "scan-interval",
    "scale-down-unneeded-time",
    "scale-down-delay-after-add",
    "scale-down-utilization-threshold",
    "scale-down-enabled",
)
"""What the cluster autoscaler is told about time, with the names of its command line."""


def _moving(template: Mapping[str, Any]) -> Facts:
    """Return what a pod says about nodes that go, and what a node autoscaler was told."""
    out: Facts = {}
    notes = text_map(mapping(template.get("metadata")).get("annotations"))
    if (
        str(notes.get("cluster-autoscaler.kubernetes.io/safe-to-evict")).lower() == "false"
        or str(notes.get("karpenter.sh/do-not-disrupt")).lower() == "true"
    ):
        out["stays"] = True
    for container in mappings(mapping(template.get("spec")).get("containers")):
        if "cluster-proportional-autoscaler" in str(container.get("image")):
            out["sizes_by_nodes"] = True
        if "cluster-autoscaler" not in str(container.get("image")):
            continue
        words = [*as_list(container.get("command")), *as_list(container.get("args"))]
        pairs = (str(w).lstrip("-").partition("=") for w in words if isinstance(w, str))
        flags: dict[str, JSONValue] = {n: v for n, _, v in pairs if n in _FLAGS and v}
        if flags:
            out["autoscaler_flags"] = flags
    return out


def _workload(type_: str, data: Mapping[str, Any], defaults: ContainerDefaults | None) -> Facts:
    spec = mapping(data.get("spec"))
    path = _POD_PATHS[type_]
    template = _at(data, *path) if path else mapping(data)
    labels = text_map(mapping(template.get("metadata")).get("labels"))
    out: Facts = {}
    if type_ == "kubernetes_rollout" and not template:
        reference = _at(spec, "workloadRef")
        if isinstance(reference.get("name"), str):
            out["workload_ref"] = reference["name"]
    else:
        out.update(describe_pod(mapping(template.get("spec")), labels, defaults))
    if labels:
        out["pod_labels"] = labels
    mesh = _mesh(text_map(mapping(template.get("metadata")).get("annotations")), labels)
    if mesh is not None:
        out["mesh"] = mesh
    out.update(_moving(template))
    if type_ in _REPLICATED:
        replicas, by_default = _count(spec.get("replicas"), 1)
        out["replicas"] = replicas
        if by_default:
            out["replicas_by_default"] = True
    if type_ == "kubernetes_rollout":
        out.update(rollout_strategy(spec))
    if type_ == "kubernetes_scaled_job":
        out.update(scaled_job(spec))
    if type_ == KNATIVE:
        out.update(knative_service(spec))
    if type_ == "kubernetes_stateful_set":
        claims: list[JSONValue] = [
            describe_claim(c, "data") for c in mappings(spec.get("volumeClaimTemplates"))
        ]
        if claims:
            out["volume_claims"] = claims
        if spec.get("podManagementPolicy") != "Parallel":
            out["one_by_one"] = True
        if isinstance(spec.get("serviceName"), str):
            out["service_name"] = spec["serviceName"]
    if type_ in ("kubernetes_job", "kubernetes_cron_job"):
        job = spec if type_ == "kubernetes_job" else _at(data, "spec", "jobTemplate", "spec")
        for name, key in (("parallelism", "parallelism"), ("completions", "completions")):
            value, _ = _count(job.get(key), 1)
            out[name] = value
        if isinstance(job.get("activeDeadlineSeconds"), int):
            out["active_deadline_seconds"] = job["activeDeadlineSeconds"]
        if type_ == "kubernetes_cron_job":
            schedule = spec.get("schedule")
            if isinstance(schedule, str | Unknown):
                out["schedule"] = schedule
            if spec.get("suspend") is True:
                out["suspended"] = True
    return out


def _ports(values: object) -> list[JSONValue]:
    out: list[JSONValue] = []
    for port in mappings(values):
        item: dict[str, JSONValue] = {
            k: port[k]
            for k in ("name", "port", "targetPort", "protocol", "nodePort", "appProtocol")
            if isinstance(port.get(k), str | int)
        }
        out.append(item)
    return out


def _service(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    kind = spec.get("type")
    out: Facts = {
        "service_type": kind if isinstance(kind, str | Unknown) else "ClusterIP",
        "ports": _ports(spec.get("ports")),
    }
    selector = text_map(spec.get("selector"))
    if selector:
        out["selector"] = selector
    if spec.get("clusterIP") == "None":
        out["headless"] = True
    for name, key in (
        ("load_balancer_class", "loadBalancerClass"),
        ("external_name", "externalName"),
        ("load_balancer_ip", "loadBalancerIP"),
        ("traffic_distribution", "trafficDistribution"),
        ("session_affinity", "sessionAffinity"),
        ("external_traffic_policy", "externalTrafficPolicy"),
        ("internal_traffic_policy", "internalTrafficPolicy"),
    ):
        if isinstance(spec.get(key), str):
            out[name] = spec[key]
    stays = _at(spec, "sessionAffinityConfig", "clientIP").get("timeoutSeconds")
    if isinstance(stays, int) and not isinstance(stays, bool):
        out["session_affinity_timeout"] = stays
    return out


def _backend(value: object) -> dict[str, JSONValue]:
    """Return the service a rule sends requests to, in the old shape or the new one."""
    backend = mapping(value)
    service = mapping(backend.get("service"))
    name = service.get("name") or backend.get("serviceName")
    port = mapping(service.get("port"))
    number = port.get("number") or port.get("name") or backend.get("servicePort")
    out: dict[str, JSONValue] = {}
    if isinstance(name, str):
        out["service"] = name
    if isinstance(number, str | int):
        out["port"] = number
    return out


def _ingress(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    annotations = _at(data, "metadata", "annotations")
    chosen = spec.get("ingressClassName") or annotations.get("kubernetes.io/ingress.class")
    rules: list[JSONValue] = []
    whole = _backend(spec.get("defaultBackend") or spec.get("backend"))
    if whole:
        rules.append(dict(whole))
    for rule in mappings(spec.get("rules")):
        host = rule.get("host")
        for path in mappings(mapping(rule.get("http")).get("paths")):
            item = _backend(path.get("backend"))
            if isinstance(host, str):
                item["host"] = host
            if isinstance(path.get("path"), str):
                item["path"] = path["path"]
            if path.get("pathType") == "Exact":
                item["path_type"] = "Exact"
            rules.append(dict(item))
    out: Facts = {"rules": rules}
    if isinstance(chosen, str | Unknown):
        out["ingress_class"] = chosen
    if mappings(spec.get("tls")):
        out["tls"] = True
    return out


def _gateway(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    out: Facts = {"listeners": _ports(spec.get("listeners"))}
    if isinstance(spec.get("gatewayClassName"), str | Unknown):
        out["gateway_class"] = spec["gatewayClassName"]
    return out


def _route(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    parents: list[JSONValue] = []
    for parent in mappings(spec.get("parentRefs")):
        item = {k: str(parent[k]) for k in ("name", "namespace", "kind") if k in parent}
        parents.append(dict(item))
    rules: list[JSONValue] = []
    for rule in mappings(spec.get("rules")):
        for backend in mappings(rule.get("backendRefs")):
            if backend.get("kind", "Service") == "Service" and isinstance(backend.get("name"), str):
                item2: dict[str, JSONValue] = {"service": backend["name"]}
                for key in ("port", "weight", "namespace"):
                    if isinstance(backend.get(key), str | int):
                        item2[key] = backend[key]
                rules.append(item2)
    return {"parents": parents, "rules": rules, **route_rules(spec)}


def _claim(data: Mapping[str, Any]) -> Facts:
    found = describe_claim(data, "claim")
    asked = _at(data, "spec", "resources", "requests").get("storage")
    out: Facts = {"size_gib": found["size_gib"]}
    if found["size_gib"] is None:
        given = isinstance(asked, Unknown)
        out["size_gib"] = asked if given else Unknown.of("the claim gives no readable size")
    for key in ("storage_class", "access_modes"):
        if key in found:
            out[key] = found[key]
    old = _at(data, "metadata", "annotations").get("volume.beta.kubernetes.io/storage-class")
    if "storage_class" not in out and isinstance(old, str):
        out["storage_class"] = old
    if isinstance(_at(data, "spec").get("volumeName"), str):
        out["volume_name"] = _at(data, "spec")["volumeName"]
    return out


def _volume(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    out: Facts = {"size_gib": gibibytes(mapping(spec.get("capacity")).get("storage"))}
    if isinstance(spec.get("storageClassName"), str):
        out["storage_class"] = spec["storageClassName"]
    csi = mapping(spec.get("csi"))
    if isinstance(csi.get("driver"), str):
        out["driver"] = csi["driver"]
    if isinstance(csi.get("volumeHandle"), str):
        out["volume_handle"] = csi["volumeHandle"]
    for kind in ("nfs", "hostPath", "local", "awsElasticBlockStore", "gcePersistentDisk"):
        if kind in spec:
            out["driver"] = kind
    return out


def _storage_class(data: Mapping[str, Any]) -> Facts:
    out: Facts = {}
    if isinstance(data.get("provisioner"), str):
        out["provisioner"] = data["provisioner"]
    parameters = text_map(data.get("parameters"))
    if parameters:
        out["parameters"] = parameters
    annotations = _at(data, "metadata", "annotations")
    chosen = annotations.get("storageclass.kubernetes.io/is-default-class")
    if str(chosen).lower() == "true":
        out["is_default"] = True
    return out


def _config_map(data: Mapping[str, Any]) -> Facts:
    values = mapping(data.get("data"))
    keys: list[JSONValue] = [*sorted(str(k) for k in values)[:200]]
    out: Facts = {"keys": keys}
    hosts = hosts_in((str(k), v) for k, v in values.items() if isinstance(v, str))
    if hosts:
        out["connections"] = list(hosts)
    return {**out, **(autoscaler_settings(data) or {})}


def _quota(data: Mapping[str, Any]) -> Facts:
    hard = mapping(_at(data, "spec").get("hard"))
    out: Facts = {}
    for name, keys, read in (
        ("cpu", ("requests.cpu", "cpu"), cores),
        ("memory_gib", ("requests.memory", "memory"), gibibytes),
        ("pods", ("pods", "count/pods"), parse_quantity),
        ("load_balancers", ("services.loadbalancers",), parse_quantity),
    ):
        for key in keys:
            if (found := read(hard.get(key))) is not None:
                out[name] = found
                break
    return out


def _limit_range(data: Mapping[str, Any]) -> Facts:
    found = limit_defaults(_at(data, "spec"))
    pairs = {
        "cpu_request": found.cpu_request,
        "memory_request_gib": found.memory_request,
        "cpu_limit": found.cpu_limit,
        "memory_limit_gib": found.memory_limit,
    }
    return {k: v for k, v in pairs.items() if v is not None}


def _node_pool(data: Mapping[str, Any]) -> Facts:
    """Karpenter: which machines it may start, and the most it may run."""
    spec = mapping(data.get("spec"))
    template = _at(spec, "template")
    inner = mapping(template.get("spec"))
    requirements: list[JSONValue] = []
    for rule in mappings(inner.get("requirements") or spec.get("requirements")):
        requirements.append(
            {
                "key": str(rule.get("key")),
                "operator": str(rule.get("operator") or "In"),
                "values": [str(v) for v in as_list(rule.get("values")) if isinstance(v, str | int)],
            }
        )
    taints: list[JSONValue] = [
        {k: str(t[k]) for k in ("key", "value", "effect") if isinstance(t.get(k), str)}
        for t in mappings(inner.get("taints"))
    ]
    limits = mapping(spec.get("limits"))
    limits = mapping(limits.get("resources")) or limits  # the old API nested them
    out: Facts = {"requirements": requirements, "taints": taints}
    labels = text_map(_at(template, "metadata").get("labels"))
    if labels:
        out["node_labels"] = labels
    for name, value in (
        ("cpu_limit", cores(limits.get("cpu"))),
        ("memory_limit_gib", gibibytes(limits.get("memory"))),
        ("nodes_limit", parse_quantity(limits.get("nodes"))),
        ("replicas", parse_quantity(spec.get("replicas"))),
        ("weight", parse_quantity(spec.get("weight"))),
        ("consolidate_after_s", _idle_time(_at(spec, "disruption").get("consolidateAfter"))),
        ("disrupted_share", _budgets(_at(spec, "disruption").get("budgets"))),
    ):
        if value is not None:
            out[name] = value
    if _at(spec, "disruption").get("consolidationPolicy") == "WhenEmpty":
        out["only_empty"] = True
    node_class = mapping(inner.get("nodeClassRef"))
    for name, key in (("node_class", "name"), ("node_class_group", "group")):
        if isinstance(node_class.get(key), str):
            out[name] = node_class[key]
    return out


_NEVER_S: Final = 1e9


def _idle_time(value: object) -> float | None:
    """Return Karpenter's ``consolidateAfter`` in seconds; ``Never`` is a long time."""
    return _NEVER_S if value == "Never" else seconds(value)


def _budgets(value: object) -> float | None:
    """Return the share of its nodes that a NodePool lets go at once; None when it says nothing.

    A count is a negative number. Of several the smallest holds, and those of some hours are left
    out, because the nodes here have no such hours.
    """
    found: list[float] = []
    for budget in mappings(value):
        nodes = str(budget.get("nodes") or "10%")
        amount = parse_quantity(nodes.removesuffix("%"))
        if amount is not None and "schedule" not in budget:
            found.append(amount / 100 if nodes.endswith("%") else -amount)
    if not found:
        return None
    return 0.0 if 0.0 in found else min(found, key=abs)


def _priority(data: Mapping[str, Any]) -> Facts:
    value = data.get("value")  # below 0 for pods that only hold a place
    known = isinstance(value, int) and not isinstance(value, bool)
    out: Facts = {"value": float(value) if known else 0.0}  # type: ignore[arg-type]
    if data.get("globalDefault") is True:
        out["is_default"] = True
    return out


def _machines(data: Mapping[str, Any]) -> Facts:
    """The bounds OpenShift gives a MachineSet; its own operator hands them on."""
    spec = mapping(data.get("spec"))
    bounds = {
        "min_replicas": parse_quantity(spec.get("minReplicas")),
        "max_replicas": parse_quantity(spec.get("maxReplicas")),
    }
    return {name: value for name, value in bounds.items() if value is not None}


def _node_class(data: Mapping[str, Any]) -> Facts:
    """The disk each of its nodes gets: a volume list, or one size in EKS Auto Mode."""
    spec = mapping(data.get("spec"))
    volumes = [mapping(d.get("ebs")) for d in mappings(spec.get("blockDeviceMappings"))]
    sizes = [gibibytes(v.get("volumeSize")) for v in volumes]
    out: Facts = {}
    whole = gibibytes(mapping(spec.get("ephemeralStorage")).get("size"))
    if volumes and all(s is not None for s in sizes):
        out["volume_gib"] = sum(s for s in sizes if s is not None)
    elif whole is not None:
        out["volume_gib"] = whole
    kinds = {str(v["volumeType"]) for v in volumes if v.get("volumeType")}
    if len(kinds) == 1:
        out["volume_type"] = kinds.pop()
    return out


def _budget(data: Mapping[str, Any]) -> Facts:
    spec = mapping(data.get("spec"))
    out: Facts = {}
    selector = text_map(_at(spec, "selector", "matchLabels"))
    if selector:
        out["selector"] = selector
    for name, key in (("min_available", "minAvailable"), ("max_unavailable", "maxUnavailable")):
        if isinstance(spec.get(key), str | int):
            out[name] = spec[key]
    return out


def _chart(data: Mapping[str, Any]) -> Facts:
    named = ((k, data.get(k)) for k in ("chart", "version", "repository"))
    return {k: str(v) for k, v in named if v is not None}


def _class(key: str) -> Callable[[Mapping[str, Any]], Facts]:
    def describe(data: Mapping[str, Any]) -> Facts:
        name = _at(data, "spec").get(key)
        return {"controller": name} if isinstance(name, str) else {}

    return describe


_DESCRIBE: Final[Mapping[str, Callable[[Mapping[str, Any]], Facts]]] = {
    "helm_chart": _chart,
    "kubernetes_service": _service,
    "kubernetes_ingress": _ingress,
    "kubernetes_ingress_class": _class("controller"),
    "kubernetes_gateway": _gateway,
    "kubernetes_gateway_class": _class("controllerName"),
    "kubernetes_http_route": _route,
    "kubernetes_horizontal_pod_autoscaler": autoscaler,
    "kubernetes_http_scaled_object": http_scaled_object,
    "kubernetes_interceptor_route": interceptor_route,
    "kubernetes_scaled_object": scaled_object,
    "kubernetes_vertical_pod_autoscaler": vertical_autoscaler,
    "kubernetes_virtual_service": describe_virtual_service,
    "kubernetes_destination_rule": describe_destination,
    "kubernetes_traffic_split": describe_split,
    "kubernetes_canary": describe_flagger,
    "kubernetes_persistent_volume_claim": _claim,
    "kubernetes_persistent_volume": _volume,
    "kubernetes_storage_class": _storage_class,
    "kubernetes_config_map": _config_map,
    "kubernetes_resource_quota": _quota,
    "kubernetes_limit_range": _limit_range,
    "kubernetes_machine_autoscaler": _machines,
    "kubernetes_node_class": _node_class,
    "kubernetes_node_pool": _node_pool,
    "kubernetes_pod_disruption_budget": _budget,
    "kubernetes_priority_class": _priority,
}
