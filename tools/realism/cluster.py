"""Run a small Kubernetes cluster in a container, let a real HorizontalPodAutoscaler work, compare.

k3s runs in one container of its own; nothing is installed on the machine. The objects below are
applied to it and given to ``stackweight load``, the same files. Then a load that rises and falls
is sent to the Service, the pods are counted as the cluster reports them, and both are put side by
side, together with what the simulator of the test matrix says (``support/autoscalers.py``).

    cd tools/realism
    PYTHONPATH=../../packages/core/tests uv run python cluster.py --json cluster.json

See ``README.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import shutil
import statistics
import subprocess  # nosec B404  # runs Docker and stackweight with arguments written in this file
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from itertools import pairwise
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Self

import yaml
from app import SPREAD
from containers import HERE, PACKAGES, Priority, _run_docker, docker
from loadgen import Sample, run
from quiet import Watch, settle
from support.autoscalers import DOWN, UP, Behaviour, PodAutoscaler, PodMetric
from support.fleet import Balancer, Fleet
from support.shape_simulator import Counted, World

K3S: Final = (
    "rancher/k3s:v1.34.3-k3s1"
    "@sha256:71abd3a56f57884c62732e0e0d87606052cb5f8555b7db7e8e33c04570b8175c"
)
IMAGES: Final = {
    "rancher/mirrored-pause:3.6": (
        "sha256:74c4244427b7312c5b901fe0f67cbc53683d06f4f24c6faee65d4182bf0fa893"
    ),
    "rancher/mirrored-coredns-coredns:1.13.1": (
        "sha256:9b9128672209474da07c91439bf15ed704ae05ad918dd6454e5b6ae14e35fee6"
    ),
    "rancher/mirrored-metrics-server:v0.8.0": (
        "sha256:89258156d0e9af60403eafd44da9676fd66f600c7934d468ccc17e42b199aee2"
    ),
    "rancher/klipper-helm:v0.9.12-build20251215": (
        "sha256:9fbadb1e55ea0030dacc82d7c8c744f350b4be82305df3757950348a25393533"
    ),
    "rancher/mirrored-library-traefik:3.5.1": (
        "sha256:c56901603318ee375477ee5c3f50d175d3ec42dc102efc2f1158f0756ba4dffa"
    ),
    "python:3.13-slim": ("sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f"),
}
"""What k3s and the pods run, each with its digest. They are pulled by Docker and handed over as a
file, as k3s documents for machines without internet access, so the cluster itself pulls nothing."""
_CONTAINERD: Final = """imports = ["/etc/oom-score.toml"]
{{ template "base" . }}
"""
"""k3s' template for containerd's settings, with one file more. https://docs.k3s.io/advanced"""
_OOM_SCORE: Final = """version = 3
[plugins.'io.containerd.cri.v1.runtime']
  restrict_oom_score_adj = true
"""
"""containerd then never asks for a lower OOM score than its own. That is its documented setting for
hosts that don't let a container lower it; such a pod only has less protection when memory runs out.
https://github.com/containerd/containerd/blob/main/docs/cri/config.md"""
CPU_MS: Final = 10
LIMIT, REQUEST = 0.3, 0.2
"""CPUs a pod may use and asks for: eight of them fit beside k3s on three cores."""
TARGET: Final = 60
READY_S: Final = 4.0
"""Time from the wish for a pod to its first request, used until it has been measured."""
SERVICE_PORT, INGRESS_PORT = 30080, 30081

_POD: Final = """
apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}, namespace: shop}}
spec:
  replicas: {replicas}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      terminationGracePeriodSeconds: 10
      containers:
        - name: app
          image: python:3.13-slim
          imagePullPolicy: Never
          workingDir: /srv
          command: [python, -m, uvicorn, "app:app", --host, 0.0.0.0, --no-access-log,
                    --log-level, warning]
          env:
            - {{name: CPU_MS, value: "{cpu_ms}"}}
            - {{name: PYTHONPATH, value: /packages}}
          resources:
            requests: {{cpu: {request}m, memory: 64Mi}}
            limits: {{cpu: {limit}m, memory: 256Mi}}
          readinessProbe: {{tcpSocket: {{port: 8000}}, periodSeconds: 1}}
          lifecycle: {{preStop: {{sleep: {{seconds: 3}}}}}}
          volumeMounts:
            - {{name: packages, mountPath: /packages, readOnly: true}}
            - {{name: code, mountPath: /srv, readOnly: true}}
      volumes:
        - {{name: packages, hostPath: {{path: /packages}}}}
        - {{name: code, hostPath: {{path: /srv}}}}
---
apiVersion: v1
kind: Service
metadata: {{name: {name}, namespace: shop}}
spec:
  type: NodePort
  selector: {{app: {name}}}
  ports: [{{port: 80, targetPort: 8000{port}}}]
"""
_SCALER: Final = """
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {{name: web, namespace: shop}}
spec:
  scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: web}}
  minReplicas: 2
  maxReplicas: 8
  metrics:
    - type: Resource
      resource: {{name: cpu, target: {{type: Utilization, averageUtilization: {target}}}}}
{behavior}"""
_ROUTE: Final = """
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {name: shop, namespace: shop}
spec:
  gatewayClassName: traefik
  listeners: [{name: http, port: 8000, protocol: HTTP}]
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {name: shop, namespace: shop}
spec:
  parentRefs: [{name: shop}]
  hostnames: [shop.test]
  rules:
    - backendRefs:
        - {name: web, port: 80, weight: 80}
        - {name: next, port: 80, weight: 20}
"""
_TRAEFIK: Final = f"""
apiVersion: helm.cattle.io/v1
kind: HelmChartConfig
metadata: {{name: traefik, namespace: kube-system}}
spec:
  valuesContent: |-
    providers: {{kubernetesGateway: {{enabled: true}}}}
    gateway: {{enabled: false}}
    service: {{type: NodePort}}
    ports: {{web: {{nodePort: {INGRESS_PORT}}}}}
"""


@dataclass(frozen=True)
class Case:
    """One autoscaler and the load it gets.

    Attributes:
        name: Its name in the results.
        points: ``(seconds, multiple of the usual load)``.
        behavior: The ``behavior`` of the autoscaler, as it is written in the file.
        up: The same for the simulator.
        down: The same for the simulator.
    """

    name: str
    points: tuple[tuple[float, float], ...]
    behavior: str = ""
    up: Behaviour = UP
    down: Behaviour = DOWN

    @property
    def lasts(self) -> float:
        """Seconds played."""
        return self.points[-1][0]

    def level(self, t: float) -> float:
        """Return the load at a moment as a multiple of the usual one."""
        for (a, x), (b, y) in pairwise(self.points):
            if t <= b:
                return x + (y - x) * max(t - a, 0.0) / (b - a)
        return self.points[-1][1]


CASES: Final = (
    Case("HPA, as it comes", ((0, 1), (60, 1), (65, 4), (240, 4), (245, 1), (630, 1))),
    Case(
        "HPA, one pod every 30 s, both ways", ((0, 1), (45, 1), (50, 4), (270, 4), (275, 1),
                                               (420, 1)),
        """  behavior:
    scaleUp: {policies: [{type: Pods, value: 1, periodSeconds: 30}]}
    scaleDown:
      stabilizationWindowSeconds: 30
      policies: [{type: Pods, value: 1, periodSeconds: 30}]
""",
        Behaviour((("Pods", 1, 30),)), Behaviour((("Pods", 1, 30),), 30.0),
    ),
)  # fmt: skip
USUAL_USE: Final = 0.4
"""CPU of the two first pods at the usual load, as a share of what they ask for."""


class Cluster:
    """k3s in a container, with the pods' images and this repository's code in it."""

    def __init__(self, parent: str | None) -> None:
        """Describe it; ``with`` starts it."""
        self.parent = parent
        self.id = f"swr-{uuid.uuid4().hex[:8]}"
        self.host = ""
        self.folder = Path(tempfile.mkdtemp(prefix="swr-"))

    def __enter__(self) -> Self:
        """Start it and wait until the metrics server answers."""
        images = self.folder / "images"
        images.mkdir()
        for image, digest in IMAGES.items():
            if _run_docker("image", "inspect", image).returncode:
                # Pulled by its digest, and named as the cluster asks for it.
                exact = f"{image.partition(':')[0]}@{digest}"
                docker("pull", "-q", exact)
                docker("tag", exact, image)
        docker("save", "-o", str(images / "all.tar"), *IMAGES)
        (self.folder / "containerd.tmpl").write_text(_CONTAINERD, encoding="utf-8")
        (self.folder / "oom-score.toml").write_text(_OOM_SCORE, encoding="utf-8")
        settings = "/var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.tmpl"
        group = [f"--cgroup-parent={self.parent}"] if self.parent is not None else []
        docker(
            "run", "-d", "--rm", *group, "--name", self.id,
            # As k3s documents for Docker. The kubelet makes its control groups below the
            # container's own, not beside them.
            "--privileged", "--cgroupns=private", "--tmpfs", "/run", "--tmpfs", "/var/run",
            # Not pinned to cores: the kubelet gives its pods all the machine's, which the kernel
            # refuses below a container that has fewer.
            "--cpus=3",
            "-v", f"{images}:/var/lib/rancher/k3s/agent/images:ro",
            "-v", f"{self.folder / 'containerd.tmpl'}:{settings}:ro",
            "-v", f"{self.folder / 'oom-score.toml'}:/etc/oom-score.toml:ro",
            "-v", f"{PACKAGES}:/packages:ro", "-v", f"{HERE}:/srv:ro",
            K3S, "server", "--disable=servicelb", "--disable=local-storage",
            "--disable-cloud-controller",
        )  # fmt: skip
        try:
            form = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
            self.host = docker("inspect", "-f", form, self.id)
            self.until(lambda: "Ready" in self.kubectl("get", "nodes", "--no-headers"), 120)
            self.apply(_TRAEFIK)
            self.apply("apiVersion: v1\nkind: Namespace\nmetadata: {name: shop}\n")
            self.until(lambda: bool(self.kubectl("top", "nodes", "--no-headers")), 240)
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Remove the container and its volumes."""
        self.stop()

    def stop(self) -> None:
        """Remove what this object started."""
        _run_docker("rm", "-f", "-v", self.id)
        shutil.rmtree(self.folder, ignore_errors=True)

    def kubectl(self, *args: str) -> str:
        """Run kubectl in the cluster."""
        return docker("exec", self.id, "kubectl", *args)

    def apply(self, text: str) -> None:
        """Apply objects."""
        program = shutil.which("docker") or "docker"
        command = [program, "exec", "-i", self.id, "kubectl", "apply", "-f", "-"]
        done = subprocess.run(  # noqa: S603  # nosec B603
            command, input=text, capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise RuntimeError(done.stderr.strip())

    @staticmethod
    def until(ready: Callable[[], bool], patience_s: float) -> None:
        """Wait until something is so."""
        ends = time.monotonic() + patience_s
        while True:
            try:
                if ready():
                    return
            except RuntimeError:
                pass
            if time.monotonic() > ends:
                raise RuntimeError("the cluster does not become ready")
            time.sleep(1)

    def rolled_out(self, *names: str) -> None:
        """Wait until every pod of these Deployments is ready."""
        for name in names:
            self.kubectl("-n", "shop", "rollout", "status", f"deployment/{name}", "--timeout=120s")

    def cpu_ms(self, name: str) -> float:
        """Return the CPU time that the pods of a Deployment have used, in milliseconds."""
        return math.fsum(self.cpu_by_pod(name).values())

    def cpu_by_pod(self, name: str) -> dict[str, float]:
        """Return the same for each of its pods, by its ID."""
        pods = self.kubectl("-n", "shop", "get", "pods", "-l", f"app={name}", "-o",
                            "jsonpath={.items[*].metadata.uid}").split()  # fmt: skip
        used: dict[str, float] = {}
        for uid in pods:
            script = (
                f"cat $(find /sys/fs/cgroup -path '*pod{uid}/cpuacct.usage' | head -1) 2>/dev/null"
                f" || cat $(find /sys/fs/cgroup -path '*pod{uid}/cpu.stat' | head -1)"
            )
            text = docker("exec", self.id, "sh", "-c", script)
            whole = text.startswith("usage_usec")
            used[uid] = float(text.split()[1]) / 1000 if whole else float(text) / 1e6
        return used


class Pods(threading.Thread):
    """Follows a Deployment as the cluster reports it: one watch, no polling."""

    def __init__(self, cluster: Cluster) -> None:
        """Start watching."""
        super().__init__(daemon=True)
        self.seen: list[tuple[float, int, int]] = []
        """When, the pods wanted and the pods ready."""
        self.cluster = cluster
        self.ended = threading.Event()
        self.start()

    def run(self) -> None:
        """Note every change."""
        program = shutil.which("docker") or "docker"
        form = "jsonpath={.spec.replicas} {.status.readyReplicas}{'\\n'}"
        command = [program, "exec", self.cluster.id, "kubectl", "-n", "shop", "get", "deployment",
                   "web", "-w", "-o", form]  # fmt: skip
        with subprocess.Popen(  # noqa: S603  # nosec B603
            command, stdout=subprocess.PIPE, text=True
        ) as watch:
            threading.Thread(target=self._ends, args=(watch,), daemon=True).start()
            for line in watch.stdout or ():
                numbers = [int(n) for n in line.split()]
                if len(numbers) == 2 and (not self.seen or self.seen[-1][1:] != tuple(numbers)):
                    self.seen.append((time.perf_counter(), numbers[0], numbers[1]))

    def _ends(self, watch: subprocess.Popen[str]) -> None:
        self.ended.wait()
        watch.kill()

    def stop(self) -> None:
        """End the watch."""
        self.ended.set()
        self.join()


@dataclass
class Told:
    """What one teller says about a case: the real cluster, the simulator or Stackweight."""

    pods: list[tuple[float, float]]
    """Ready pods at each change."""
    mean: float = math.nan
    p95: float = math.nan
    failed: float = 0.0
    worst: float = math.nan


@dataclass
class Result:
    """One case."""

    case: str
    rate: float
    cost_ms: float
    wait_ms: float
    ready_s: float
    measured: list[Told] = field(default_factory=list)
    simulated: list[Told] = field(default_factory=list)
    predicted: Told | None = None
    disturbed: list[str] = field(default_factory=list)


def objects(case: Case) -> str:
    """Return the files of a case: what the cluster gets and what Stackweight reads."""
    web = _POD.format(name="web", replicas=2, cpu_ms=CPU_MS, request=round(1000 * REQUEST),
                      limit=round(1000 * LIMIT), port=f", nodePort: {SERVICE_PORT}")  # fmt: skip
    return f"{web}---{_SCALER.format(target=TARGET, behavior=case.behavior)}"


def definition(case: Case, rate: float, cost: tuple[float, float], ready_s: float) -> str:
    """Describe what a request does and the load over time, as a user would."""
    at = "kubernetes.kubernetes_deployment.shop/web"
    return yaml.safe_dump(
        {
            "version": 1,
            "drivers": {"rate": {"kind": "count", "value": rate}},
            "services": {"network": {"kind": "api", "description": "The way and the client"}},
            "actions": {"request": {"rate": "drivers.rate", "request": {"at": at, "steps": [
                {"do": "compute", "time": f"{cost[0]:.4f}ms"},
                {"do": "call", "to": "service.network", "wait": f"{cost[1]:.4f}ms"}]}}},
            "runtime": [{"target": at, "order": "in_order", "concurrency": 1,
                         "variability": round(_varies(cost[0]), 3), "ready_after": ready_s}],
            "clients": {"timeout": "20s", "waits": 0.3},
            "load_profile": {"kind": "points", "points": [list(p) for p in case.points],
                             "duration": case.lasts, "step": 5, "repeats": False},
        },
        sort_keys=False,
    )  # fmt: skip


def _varies(cost_ms: float) -> float:
    return SPREAD * min(CPU_MS / cost_ms, 1.0)


def _worst(started: Sequence[float], took: Sequence[float]) -> float:
    """Return the worst average of ten seconds, in milliseconds."""
    parts: dict[int, list[float]] = {}
    for due, ms in zip(started, took, strict=True):
        parts.setdefault(int(due / 10), []).append(ms)
    return max(statistics.fmean(p) for p in parts.values()) if parts else math.nan


def predict(case: Case, text: str) -> Told:
    """Ask ``stackweight load`` about the files that the cluster runs."""
    with tempfile.TemporaryDirectory(prefix="swr-") as folder:
        stack = Path(folder) / "k8s"
        stack.mkdir()
        (stack / "shop.yaml").write_text(objects(case), encoding="utf-8")
        load = Path(folder) / "load.yaml"
        load.write_text(text, encoding="utf-8")
        command = [sys.executable, "-m", "stackweight", "load", str(stack), "--definitions",
                   str(load), "--format", "json"]  # fmt: skip
        done = subprocess.run(  # noqa: S603  # nosec B603
            command, capture_output=True, text=True, check=False
        )
    if done.returncode not in (0, 3):
        raise RuntimeError(done.stderr.strip() or done.stdout.strip())
    timeline = _timeline(json.loads(done.stdout))
    action = timeline["actions"][0]
    times = timeline["times_s"]
    pool = next((p for p in timeline["pools"] if p["address"].endswith("shop/web")), None)
    served = action["served_per_s"]
    whole = sum(served)
    by_ten: dict[int, list[float]] = {}
    for t, mean in zip(times, action["mean_ms"], strict=True):
        by_ten.setdefault(int(t / 10), []).append(mean)
    return Told(
        _changes(list(zip(times, pool["serving"], strict=True))) if pool else [(0.0, 2.0)],
        sum(s * m for s, m in zip(served, action["mean_ms"], strict=True)) / whole,
        sum(s * p for s, p in zip(served, action["p95_ms"], strict=True)) / whole,
        timeline["summary"]["error_rate"],
        max(statistics.fmean(v) for v in by_ten.values()),
    )


def _timeline(found: Any) -> dict[str, Any]:  # noqa: ANN401
    """Find the simulation in the output, wherever it is."""
    if isinstance(found, dict):
        if {"times_s", "pools"} <= found.keys():
            return found
        for part in found.values():
            try:
                return _timeline(part)
            except LookupError:
                continue
    raise LookupError("the output has no simulation")


def _changes(series: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    out = [series[0]]
    out += [b for a, b in pairwise(series) if b[1] != a[1]]
    return out


def simulate(case: Case, rate: float, cost: tuple[float, float], ready_s: float,
             seed: int) -> Told:  # fmt: skip
    """Play the case with the simulator of the test matrix."""
    world = World(seed)
    fleet = Fleet(world, count=2, cores=1, quota=LIMIT, host_cores=1, work=cost[0] / 1000,
                  wait=cost[1] / 1000, waiting=100_000, ready_after=ready_s,
                  spread=_varies(cost[0]), balancer=Balancer(drain=10.0))  # fmt: skip
    PodAutoscaler(fleet, 2, 8, (PodMetric("cpu", TARGET, REQUEST),), case.up, case.down).begin()
    counted = Counted(begun=0.0)
    most = rate * max(m for _, m in case.points)
    world.arrivals(lambda t: rate * case.level(t), most, case.lasts,
                   lambda: world.start(fleet.request(counted)))  # fmt: skip
    world.run(case.lasts)
    took = [1000 * t for t in counted.times]
    return Told(fleet.served.counts, statistics.fmean(took), 1000 * counted.quantile(0.95),
                counted.failed / counted.offered, _worst(counted.started, took))  # fmt: skip


def measure(case: Case, cluster: Cluster, options: argparse.Namespace, watch: Watch) -> Result:
    """Run one case."""
    cluster.kubectl("-n", "shop", "delete", "hpa,deployment,service", "--all", "--wait=true")
    parts = objects(case).split("---")
    cluster.apply("---".join(parts[:-1]))  # the autoscaler comes after the cost is known
    cluster.rolled_out("web")

    def send(rate: Callable[[float], float], most: float, seconds: float, seed: int) -> Sample:
        return asyncio.run(run(cluster.host, SERVICE_PORT, "/cpu", rate, most, seconds, skip=0,
                               seed=seed, timeout=20, fresh=True))  # fmt: skip

    send(lambda _: 5.0, 5.0, 5, 1)
    # What the pods use without a request, their probes included, is no part of a request's cost.
    before, begun = cluster.cpu_ms("web"), time.monotonic()
    time.sleep(10)
    idle = (cluster.cpu_ms("web") - before) / (time.monotonic() - begun)
    before, begun = cluster.cpu_ms("web"), time.monotonic()
    low = send(lambda _: 8.0, 8.0, 20, 2)
    used = cluster.cpu_ms("web") - before - idle * (time.monotonic() - begun)
    cost = used / max(low.sent, 1)
    wait = max(low.quantile(0.5) - 0.92 * cost, 0.1)
    ready_s = _starts(cluster)
    rate = USUAL_USE * 2 * REQUEST * 1000 / cost
    result = Result(case.name, rate, cost, wait, ready_s)
    # Both say what will happen before the load is sent.
    costs = (cost, wait)
    result.simulated = [simulate(case, rate, costs, ready_s, seed) for seed in range(4)]
    result.predicted = predict(case, definition(case, rate, costs, ready_s))
    for n in range(options.repeats):
        cluster.apply(parts[-1])
        # The autoscaler needs a first reading of both pods.
        send(lambda _: rate, rate, 45, 50 + n)
        pods = Pods(cluster)
        watch.begin()
        sample = send(lambda t: rate * case.level(t), rate * max(m for _, m in case.points),
                      case.lasts, 100 + n)  # fmt: skip
        pods.stop()
        noise = watch.end(0.0, sample.late_ms)
        if noise.stolen > 0.01 or sample.late_ms > 5:
            result.disturbed.append(
                f"run {n}: {noise.stolen:.2f} CPUs stolen, generator {sample.late_ms:.0f} ms late"
            )
        seen = [(max(at - sample.begun, 0.0), float(ready)) for at, _, ready in pods.seen]
        result.measured.append(
            Told(_changes(seen), sample.mean, sample.quantile(0.95),
                 sample.failed / max(len(sample.took) + sample.failed, 1),
                 _worst(sample.started, sample.took))
        )  # fmt: skip
        cluster.kubectl("-n", "shop", "delete", "hpa", "web")
        cluster.kubectl("-n", "shop", "scale", "deployment/web", "--replicas=2")
        cluster.rolled_out("web")
    return result


def _starts(cluster: Cluster) -> float:
    """Measure how long a new pod takes until it is ready, and take it away again."""
    pods = Pods(cluster)
    time.sleep(2)
    cluster.kubectl("-n", "shop", "scale", "deployment/web", "--replicas=3")
    cluster.rolled_out("web")
    time.sleep(1)
    pods.stop()
    cluster.kubectl("-n", "shop", "scale", "deployment/web", "--replicas=2")
    cluster.rolled_out("web")
    asked = next((at for at, wanted, _ in pods.seen if wanted == 3), None)
    there = next((at for at, wanted, ready in pods.seen if wanted == ready == 3), None)
    return max(there - asked, 0.5) if asked is not None and there is not None else READY_S


def shares(cluster: Cluster, seconds: float) -> list[tuple[str, float, float]]:
    """Compare who gets the requests: a Service, kept connections, and weights of a route."""
    cluster.kubectl("-n", "shop", "delete", "hpa,deployment,service", "--all", "--wait=true")
    fields = {"cpu_ms": CPU_MS, "request": round(1000 * REQUEST), "limit": round(1000 * LIMIT)}
    cluster.apply(_POD.format(name="web", replicas=2, port=f", nodePort: {SERVICE_PORT}",
                              **fields))  # fmt: skip
    cluster.apply(_POD.format(name="next", replicas=1, port="", **fields))
    cluster.apply(_ROUTE)
    cluster.rolled_out("web", "next")
    # k3s installs it with a Job of its own, so at first there is no Deployment to wait for.
    wait = "-n", "kube-system", "rollout", "status", "deployment/traefik", "--timeout=60s"
    cluster.until(lambda: bool(cluster.kubectl(*wait)), 240)
    found = []

    def used(name: str) -> float:
        return cluster.cpu_ms(name)

    time.sleep(5)
    before = used("web"), used("next")
    sample = asyncio.run(run(cluster.host, INGRESS_PORT, "/cpu", lambda _: 20.0, 20.0, seconds,
                             skip=1, seed=5, name="shop.test"))  # fmt: skip
    web, new = used("web") - before[0], used("next") - before[1]
    found.append(("HTTPRoute, weights 80 and 20: share of the second", new / (web + new), 0.2))
    found.append(("HTTPRoute: requests that fail", sample.failed / max(sample.sent, 1), 0.0))
    for fresh, name in ((True, "Service, a connection for each request"),
                        (False, "Service, connections that are kept")):  # fmt: skip
        sample = asyncio.run(run(cluster.host, SERVICE_PORT, "/cpu", lambda _: 30.0, 30.0,
                                 seconds, skip=1, seed=6, fresh=fresh))  # fmt: skip
        found.append((f"{name}: average, ms", sample.mean, math.nan))
    found += [joining(cluster, fresh) for fresh in (True, False)]
    return found


def joining(cluster: Cluster, fresh: bool) -> tuple[str, float, float]:
    """Let two pods join two others under load, and return the share of the work they get.

    A Service picks a pod for each connection. With new connections every pod gets the same.
    Connections that are kept stay with the pods they have, so there only those get to the new pods
    that the client opens later, for as many requests at once as it never had before. How many
    these are is chance, so nothing is expected.
    """
    cluster.kubectl("-n", "shop", "scale", "deployment/web", "--replicas=2")
    cluster.rolled_out("web")
    time.sleep(12)  # those that left have ended
    first = set(cluster.cpu_by_pod("web"))
    found: dict[str, dict[str, float]] = {}

    def join() -> None:
        time.sleep(10)
        cluster.kubectl("-n", "shop", "scale", "deployment/web", "--replicas=4")
        cluster.rolled_out("web")
        time.sleep(3)
        found["before"] = cluster.cpu_by_pod("web")

    helper = threading.Thread(target=join)
    helper.start()
    asyncio.run(run(cluster.host, SERVICE_PORT, "/cpu", lambda _: 25.0, 25.0, 50, skip=1, seed=7,
                    fresh=fresh))  # fmt: skip
    after = cluster.cpu_by_pod("web")
    helper.join()
    used = {uid: ms - found["before"].get(uid, 0.0) for uid, ms in after.items()}
    new = math.fsum(ms for uid, ms in used.items() if uid not in first)
    how = "a connection for each request" if fresh else "connections that are kept"
    name = f"Service, {how}: share of two pods that join two"
    return name, new / math.fsum(used.values()), 0.5 if fresh else math.nan


def _at(pods: Sequence[tuple[float, float]], t: float) -> float:
    return next((n for when, n in reversed(pods) if when <= t), pods[0][1])


def markdown(results: Sequence[Result], other: Sequence[tuple[str, float, float]]) -> str:
    """Return the tables: pods over time, then the figures."""
    lines: list[str] = []
    for r in results:
        case = next(c for c in CASES if c.name == r.case)
        lines += [f"{r.case}: {r.rate:.0f} requests a second, {r.cost_ms:.1f} ms of CPU each, "
                  f"a pod is ready after {r.ready_s:.1f} s", "",
                  "| Second | Load | Pods measured | Simulator | Stackweight |",
                  "| --- | --- | --- | --- | --- |"]  # fmt: skip
        told = r.predicted.pods if r.predicted else [(0.0, math.nan)]
        for t in range(0, int(case.lasts) + 1, 30):
            real = " / ".join(f"{_at(m.pods, t):.0f}" for m in r.measured)
            played = statistics.fmean(_at(s.pods, t) for s in r.simulated)
            lines.append(f"| {t} | {case.level(t):.1f} | {real} | {played:.1f} "
                         f"| {_at(told, t):.1f} |")  # fmt: skip
        lines += [
            "",
            "| Figure | Measured | Simulator | Stackweight |",
            "| --- | --- | --- | --- |",
        ]
        for name, unit in (("mean", "ms"), ("p95", "ms"), ("worst", "ms"), ("failed", "%")):
            many = 100 if unit == "%" else 1
            real_ = statistics.median(getattr(m, name) for m in r.measured) * many
            sim = statistics.fmean(getattr(s, name) for s in r.simulated) * many
            said = getattr(r.predicted, name) * many if r.predicted else math.nan
            lines.append(f"| {name} | {real_:.1f} {unit} | {sim:.1f} {unit} | {said:.1f} {unit} |")
        lines += ["", *(f"Disturbed: {what}" for what in r.disturbed), ""]
    if other:
        lines += ["| Who gets a request | Measured | Expected |", "| --- | --- | --- |"]
        lines += [f"| {name} | {value:.3g} | {'-' if math.isnan(wanted) else f'{wanted:.3g}'} |"
                  for name, value, wanted in other]  # fmt: skip
    return "\n".join(lines) + "\n"


def main() -> None:
    """Run the cases asked for and print the tables."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0] if __doc__ else "")
    parser.add_argument("--repeats", type=int, default=1, help="runs per case")
    parser.add_argument("--only", default="", help="only the cases with this in their name; "
                        "'shares' for who gets the requests")  # fmt: skip
    parser.add_argument("--anyway", action="store_true", help="measure on a busy machine as well")
    parser.add_argument("--json", type=Path, help="also write everything measured to this file")
    options = parser.parse_args()
    watch = Watch()
    calm = settle(watch)
    if calm.reasons and not options.anyway:
        parser.exit(2, f"This machine is too busy to measure on: {', '.join(calm.reasons)}.\n")
    priority, results, other = Priority(), [], []
    try:
        with Cluster(priority.parent) as cluster:
            for case in CASES:
                if options.only in case.name:
                    results.append(measure(case, cluster, options, watch))
            if options.only in "shares":
                other = shares(cluster, 40)
    finally:
        priority.leave()
    if options.json:
        text = json.dumps({"cases": [asdict(r) for r in results], "shares": other}, indent=2)
        options.json.write_text(text + "\n", encoding="utf-8")
    print(markdown(results, other))  # noqa: T201


if __name__ == "__main__":
    main()
