"""Take what logs say as evidence: who really got in, and who changed what.

GVA (https://github.com/morpheuslord/GPT_Vuln-analyzer) finds and reads the logs. Only counts come
back from it: for each port of a resource how many connections there were, from how many addresses,
the first and the last time; and who made a change, when. The logs themselves are never kept.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess  # nosec B404  # runs GVA's own Python, without a shell
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from stackweight.errors import StackweightError
from stackweight.hiding.values import hide_message
from stackweight.security.model import (
    LiveAlert,
    LiveChange,
    LiveCloud,
    LiveLogs,
    LiveResource,
    LiveRule,
    LiveVisits,
    RiskSeverity,
)

__all__ = ["GVA_INSTALL", "LogsError", "count_logs", "with_logs"]

GVA_INSTALL: Final = (
    'pipx install "gva-analyzer[aws] @ git+https://github.com/morpheuslord/GPT_Vuln-analyzer"'
)
_PROGRAM: Final = Path(__file__).with_name("gva_counts.py")
_KEEPS: Final = ("PATH", "HOME", "LANG", "TZ", "SYSTEMROOT", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")
_LONGEST_RUN: Final = 3600.0
_PERSON: Final = re.compile(r"arn:aws[\w-]*:(?:iam|sts)::\d*:(?P<name>.+)")
_ROLE: Final = re.compile(r"assumed-role/(?P<role>[^/]+)/(?P<session>.+)")
_MOST_NAMES: Final = 20

_NAMES: Final[Mapping[str, str]] = {
    "groupId": ":security-group/{}",
    "instanceId": ":instance/{}",
    "dBInstanceIdentifier": ":db:{}",
    "dBClusterIdentifier": ":cluster:{}",
    "roleName": "/{}",
    "bucketName": ":::{}",
    "functionName": ":function:{}",
    "clusterName": ":cluster/{}",
    "loadBalancerArn": "{}",
}
"""How the end of an ARN looks for each argument of a call that names a resource."""


class LogsError(StackweightError):
    """GVA is not installed, or the logs cannot be read."""


def count_logs(
    where: str,
    days: float,
    options: Mapping[str, str],
    go_on: Callable[[], bool] = lambda: True,
    environment: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Have GVA read logs and return what they add up to.

    Args:
        where: A folder, or a bucket such as ``s3://logs/AWSLogs``.
        days: How far back to read.
        options: How to sign in to the bucket: ``profile``, ``region``, ``role_arn``.
        go_on: Asked about twice a second. When it says no, GVA is ended.
        environment: Where the sign-in to AWS is, instead of this program's own environment.

    Raises:
        LogsError: GVA is not installed, it failed, or it was ended.
    """
    if "://" not in where:
        where = str(Path(where).resolve())
    python = str(_python())
    with tempfile.TemporaryDirectory(prefix="stackweight-gva-") as folder:
        line = [python, "-I", str(_PROGRAM), where, str(days), json.dumps(dict(options))]
        out = _asked(line, where, folder, go_on, environment)
        try:
            counts = json.loads(out)
        except ValueError:
            counts = None
        if not isinstance(counts, dict):
            msg = "GVA gave no counts back"
            raise LogsError(msg)
        try:
            counts["alerts"] = _alerts(
                python, where, days, options, Path(folder), go_on, environment
            )
        except LogsError:
            if not go_on():
                raise
            counts["alerts"] = None  # the counts are there all the same
    return counts


def _asked(
    line: list[str],
    where: str,
    folder: str,
    go_on: Callable[[], bool],
    environment: Mapping[str, str] | None,
) -> bytes:
    """Run GVA's Python and return what it wrote."""
    # GVA gets how to sign in to AWS and nothing else: no key of an AI provider, for one.
    # An empty setting is left out, because an empty profile is one that does not exist.
    given = os.environ if environment is None else environment
    env = {k: v for k, v in given.items() if v and (k in _KEEPS or k.startswith("AWS_"))}
    try:
        # The arguments are a list, and none of them is run by a shell.
        with subprocess.Popen(  # noqa: S603  # nosec B603
            line, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=folder, env=env
        ) as process:
            out, errors = _ended(process, go_on)
    except OSError as exc:
        msg = f"GVA can't be started: {exc}"
        raise LogsError(msg) from None
    if process.returncode:
        said = errors.decode("utf-8", "replace").strip().splitlines()
        why = hide_message(said[-1])[:300] if said else "no reason given"
        msg = f"GVA can't read the logs in {where}: {why}"
        raise LogsError(msg)
    return out


def _alerts(
    python: str,
    where: str,
    days: float,
    options: Mapping[str, str],
    folder: Path,
    go_on: Callable[[], bool],
    environment: Mapping[str, str] | None,
) -> list[dict[str, Any]]:
    """Return what GVA's own rules say about the logs, without the addresses they name.

    No model is asked, nothing is stored, and no rule is downloaded.
    """
    line = [python, "-I", "-m", "gva", "ingest", where, "--since", f"{max(1, round(days))}d"]
    line += ["--dry-run", "--no-automap", "--no-prompt", "--llm-mode", "off", "--quiet"]
    line += ["--progress", "off", "--no-coverage", "-o", "json", "--out-dir", str(folder / "said")]
    line += ["--state", str(folder / "said.db")]
    names = {"profile": "--profile", "region": "--region", "role_arn": "--role-arn"}
    line += [part for k, flag in names.items() if k in options for part in (flag, options[k])]
    _asked(line, where, str(folder), go_on, environment)
    rows: dict[str, dict[str, Any]] = {}
    for file in (folder / "said").glob("*.json"):
        try:
            found = json.loads(file.read_text(encoding="utf-8"))["findings"]
            for one in found:
                row = rows.setdefault(
                    str(one["rule_id"]),
                    {"code": str(one["rule_id"]), "severity": 0, "title": str(one["title"])}
                    | {"times": 0, "by": []},
                )
                row["times"] += 1
                row["severity"] = max(row["severity"], int(one["severity"]))
                named = _PERSON.fullmatch(str(one.get("subject")))
                if named is not None and len(row["by"]) < _MOST_NAMES:
                    role = _ROLE.fullmatch(named["name"])
                    said = f"{role['role']} ({role['session']})" if role else named["name"]
                    row["by"].append(said)
        except (KeyError, TypeError, ValueError, OSError):
            msg = "GVA gave something back that is not a list of alerts"
            raise LogsError(msg) from None
    return list(rows.values())


def _ended(process: subprocess.Popen[bytes], go_on: Callable[[], bool]) -> tuple[bytes, bytes]:
    """Wait for GVA and return what it wrote, as long as somebody wants that."""
    until = time.monotonic() + _LONGEST_RUN
    while True:
        try:
            return process.communicate(timeout=0.5)
        except subprocess.TimeoutExpired:
            late = time.monotonic() > until
            if not late and go_on():
                continue
        process.kill()
        process.communicate()
        msg = "GVA was still reading the logs after an hour; read fewer days" if late else "stopped"
        raise LogsError(msg)


def _python() -> Path:
    """Return the Python of GVA's own environment."""
    given = os.environ.get("STACKWEIGHT_GVA_PYTHON")
    if given:
        return Path(given)
    program = shutil.which("gva")
    if program is not None:
        folder = Path(program).resolve().parent
        found = next((p for n in ("python", "python.exe") if (p := folder / n).exists()), None)
        if found is not None:
            return found
    msg = f"GVA, which reads the logs, is not installed. Install it with:\n  {GVA_INSTALL}"
    raise LogsError(msg)


def with_logs(live: LiveCloud, counts: Mapping[str, Any]) -> LiveCloud:
    """Return the running cloud with what the logs say about its resources.

    Raises:
        LogsError: The counts are not what :func:`count_logs` gives, or there was no log at all.
    """
    first, last = counts.get("first"), counts.get("last")
    if not isinstance(first, int | float) or not isinstance(last, int | float):
        msg = (
            "there is no flow log, load balancer log or CloudTrail log of AWS from that time in "
            "what was read"
        )
        raise LogsError(msg)
    named = _Named(live)
    try:
        logs = LiveLogs(
            first=_time(first),
            last=_time(last),
            kinds=counts["kinds"],
            records=counts["records"],
            whole=not counts["cut"],
            watched=_watched(counts["watched"], named),
            visits=sorted(_visits(counts["visits"], named), key=lambda v: (v.resource, v.port)),
            changes=sorted(_changes(counts["changes"], named), key=lambda c: c.at),
            alerts=[_alert(a) for a in counts.get("alerts") or () if a["severity"] > 0],
        )
    except (KeyError, TypeError, ValueError, ValidationError):
        msg = "GVA gave something back that is not a count of logs"
        raise LogsError(msg) from None
    missed = [] if counts.get("alerts", []) is not None else ["The rules of GVA did not run."]
    return live.model_copy(update={"logs": logs, "missed": [*live.missed, *missed]})


def _alert(row: Mapping[str, Any]) -> LiveAlert:
    severities: tuple[RiskSeverity, ...] = ("low", "medium", "high", "critical")
    return LiveAlert(
        code=row["code"][:512],
        severity=severities[min(row["severity"], 4) - 1],
        title=hide_message(row["title"])[:512],
        times=row["times"],
        by=sorted({hide_message(b)[:512] for b in row["by"]}),
    )


def _time(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


class _Named:
    """The running resources by the names that logs give them."""

    def __init__(self, live: LiveCloud) -> None:
        self.resources = live.resources
        self.cards = {c: r for r in live.resources for c in r.cards}

    def card(self, name: str) -> LiveResource | None:
        """Return what a network card belongs to, or a load balancer by its name in a log."""
        return self.cards.get(name) or self._ending(f":loadbalancer/{name}")

    def about(self, names: Mapping[str, str]) -> LiveResource | None:
        """Return the resource that a call names."""
        found = (self._ending(_NAMES[k].format(v)) for k, v in names.items() if k in _NAMES)
        return next((r for r in found if r is not None), None)

    def _ending(self, end: str) -> LiveResource | None:
        return next((r for r in self.resources if r.id.endswith(end)), None)


def _watched(rows: Mapping[str, Any], named: _Named) -> dict[str, tuple[datetime, datetime]]:
    """Return from when to when a log looked at each resource."""
    out: dict[str, tuple[datetime, datetime]] = {}
    for name, (first, last) in sorted(rows.items()):
        resource = named.card(name)
        if resource is not None:
            low, high = out.get(resource.id, (_time(first), _time(last)))
            out[resource.id] = min(low, _time(first)), max(high, _time(last))
    return out


def _visits(rows: list[dict[str, Any]], named: _Named) -> Iterator[LiveVisits]:
    for row in rows:
        resource = named.card(row["at"])
        if resource is None:
            continue
        port = str(row["port"]) if row["protocol"] == "tcp" else f"udp {row['port']}"
        yield LiveVisits(
            resource=resource.id,
            log=row["log"],
            port=port,
            visits=row["visits"],
            sources=row["sources"],
            first=_time(row["first"]),
            last=_time(row["last"]),
        )


def _changes(rows: list[dict[str, Any]], named: _Named) -> Iterator[LiveChange]:
    for row in rows:
        resource = named.about(row["about"])
        if resource is None:
            continue
        yield LiveChange(
            resource=resource.id,
            what=row["what"],
            by=row["by"],
            at=_time(row["at"]),
            settings=row["settings"],
            policy=row.get("policy"),
            rules=[
                LiveRule(
                    source=_source(r["source"], named),
                    kind="group" if r["source"].startswith("sg-") else "address",
                    ports=r["ports"],
                    protocol=r["protocol"],
                )
                for r in row.get("rules", ())
            ],
        )


def _source(source: str, named: _Named) -> str:
    group = named.about({"groupId": source}) if source.startswith("sg-") else None
    return source if group is None else group.id
