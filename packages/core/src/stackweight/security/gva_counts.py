"""Count what logs say, in GVA's own Python: this file is started by that, not imported.

GVA finds the log files, opens them within its limits, tells their format and splits them into
records. This program only counts, and keeps nothing of a record: no address of a visitor, no
request, no line. Nothing is written to a disk but the counts, on standard output.

It imports nothing of Stackweight, since GVA has an environment of its own.
"""

from __future__ import annotations

import asyncio
import importlib
import ipaddress
import json
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from types import SimpleNamespace
from typing import Any, Final
from urllib.parse import urlsplit

_FLOW: Final = "vpc_flow"
_REQUESTS: Final = "alb"
_CHANGES: Final = "cloudtrail"
_PRIVATE_PORTS: Final = 32_768
"""From here up a port is one that a program was given to ask from, on Linux."""

_MOST_VISITORS: Final = 100_000
_MOST_CHANGES: Final = 20_000
_LONGEST: Final = 512
_NOT_A_CHANGE: Final = re.compile(
    r"^(Get|List|Describe|Head|Lookup|Search|Select|Batch(Get|Describe)|Test|Simulate|Decode|"
    r"Generate(DataKey|Credential|Service)|AssumeRole|ConsoleLogin|Decrypt|Encrypt|Verify)"
)


@lru_cache(maxsize=100_000)
def outside(address: str) -> bool:
    """Whether an address is one on the internet."""
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


def whole(value: object) -> int | None:
    """Return a whole number that a log writes as text."""
    text = str(value)
    return int(text) if text.isdigit() and len(text) < 16 else None


class Counts:
    """What the logs add up to."""

    def __init__(self) -> None:
        """Start with nothing."""
        self.records = 0
        self.kinds: set[str] = set()
        self.unknown = 0
        self.first: float | None = None
        self.last: float | None = None
        self.watched: dict[str, tuple[float, float]] = {}
        self.visits: dict[tuple[str, str, int, int], dict[str, Any]] = {}
        self.changes: list[dict[str, Any]] = []
        self.cut = False

    def take(self, kind: str, fields: Mapping[str, Any]) -> None:
        """Count one record."""
        self.records += 1
        if kind == _FLOW:
            self._flow(fields)
        elif kind == _REQUESTS:
            self._request(fields)
        elif kind == _CHANGES:
            self._change(fields)

    def _at(self, moment: float, watched: str | None = None) -> None:
        if watched is not None:
            low, high = self.watched.get(watched, (moment, moment))
            self.watched[watched] = min(low, moment), max(high, moment)
        self.first = moment if self.first is None else min(self.first, moment)
        self.last = moment if self.last is None else max(self.last, moment)

    # -- who came in -----------------------------------------------------------------------------

    def _flow(self, row: Mapping[str, Any]) -> None:
        card, start = str(row.get("interface-id") or ""), whole(row.get("start"))
        if not card.startswith("eni-") or start is None:
            return
        if row.get("log-status") != "SKIPDATA":
            self._at(start, card)
        port, own = whole(row.get("dstport")), whole(row.get("srcport"))
        protocol = whole(row.get("protocol"))
        if row.get("action") != "ACCEPT" or port is None or own is None or protocol not in (6, 17):
            return
        source = str(row.get("srcaddr") or "")
        if outside(source) and not outside(str(row.get("dstaddr") or "")) and asked(row, own, port):
            end = whole(row.get("end")) or start
            self._visit(("flow", card, protocol, port), source, start, end)

    def _request(self, row: Mapping[str, Any]) -> None:
        moment, name = seconds(row.get("time")), str(row.get("elb") or "")
        source = str(row.get("client:port") or "").rpartition(":")[0].strip("[]")
        if moment is None or not name:
            return
        self._at(moment, name)
        if not outside(source):
            return
        parts = str(row.get("request") or "").split(" ")
        try:
            url = urlsplit(parts[1]) if len(parts) > 1 else None
            port = url.port or {"https": 443, "http": 80}.get(url.scheme) if url else None
        except ValueError:
            port = None
        if port is not None:
            self._visit(("requests", name, 6, port), source, moment, moment)

    def _visit(
        self, key: tuple[str, str, int, int], source: str, first: float, last: float
    ) -> None:
        row = self.visits.setdefault(
            key, {"visits": 0, "from": set(), "first": first, "last": last}
        )
        row["visits"] += 1
        row["first"], row["last"] = min(row["first"], first), max(row["last"], last)
        if len(row["from"]) < _MOST_VISITORS:
            row["from"].add(source)

    # -- who changed what ------------------------------------------------------------------------

    def _change(self, row: Mapping[str, Any]) -> None:
        moment, name = seconds(row.get("eventTime")), str(row.get("eventName") or "")
        if moment is None:
            return
        self._at(moment)
        if row.get("errorCode") or row.get("readOnly") is True or _NOT_A_CHANGE.match(name):
            return
        if len(self.changes) >= _MOST_CHANGES:
            self.cut = True
            return
        asked_for = row.get("requestParameters")
        self.changes.append(
            {
                "what": name[:_LONGEST],
                "service": str(row.get("eventSource") or "").partition(".")[0][:_LONGEST],
                "by": who(row.get("userIdentity")),
                "at": moment,
                "region": str(row.get("awsRegion") or "")[:_LONGEST],
                **told(asked_for if isinstance(asked_for, Mapping) else {}),
            }
        )

    def shown(self) -> dict[str, Any]:
        """Return the counts, without a single address of a visitor."""
        return {
            "records": self.records,
            "kinds": sorted(self.kinds),
            "unknown": self.unknown,
            "first": self.first,
            "last": self.last,
            "watched": self.watched,
            "visits": [
                {
                    "log": log,
                    "at": where,
                    "protocol": "udp" if protocol == 17 else "tcp",
                    "port": port,
                    "visits": row["visits"],
                    "sources": len(row["from"]),
                    "first": row["first"],
                    "last": row["last"],
                }
                for (log, where, protocol, port), row in sorted(self.visits.items())
            ],
            "changes": self.changes,
            "cut": self.cut,
        }


def asked(row: Mapping[str, Any], own: int, port: int) -> bool:
    """Whether a record is somebody asking for something, not the answer to what the machine asked.

    A log says so when it has the direction or the flags of TCP. Without them, a port for answers
    that is asked from a port for services is taken as an answer.
    """
    if row.get("flow-direction") == "egress":
        return False
    flags = whole(row.get("tcp-flags"))
    if flags is not None and flags & 2:
        return not flags & 16
    return port < _PRIVATE_PORTS or own >= _PRIVATE_PORTS


def seconds(value: object) -> float | None:
    """Return a time as seconds."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def who(identity: object) -> str:
    """Return who did something: ``user/kim``, ``ci (run-7)``, or an AWS service."""
    if not isinstance(identity, Mapping):
        return "nobody known"
    if isinstance(identity.get("invokedBy"), str):
        return str(identity["invokedBy"])[:_LONGEST]
    arn = str(identity.get("arn") or "").rpartition(":")[2]
    kind, _, name = arn.partition("/")
    if kind == "assumed-role":
        role, _, session = name.partition("/")
        return f"{role} ({session})"[:_LONGEST] if session else role[:_LONGEST]
    return (arn or str(identity.get("type") or "") or "nobody known")[:_LONGEST]


_ABOUT: Final = {
    *("groupId", "groupName", "instanceId", "dBInstanceIdentifier", "dBClusterIdentifier"),
    *("roleName", "bucketName", "functionName", "name", "networkAclId", "routeTableId"),
    *("subnetId", "loadBalancerArn", "networkInterfaceId", "clusterName", "queueUrl"),
}
"""The arguments that name what is changed."""


def told(asked_for: Mapping[str, Any]) -> dict[str, Any]:
    """Return what a call is about: names, the policy, and the ports of firewall rules."""
    about = {
        k: v[:_LONGEST] for k, v in asked_for.items() if k in _ABOUT and isinstance(v, str) and v
    }
    policy = asked_for.get("policyArn") or asked_for.get("policyName")
    out: dict[str, Any] = {"about": about, "settings": sorted(str(k)[:100] for k in asked_for)[:50]}
    if isinstance(policy, str):
        out["policy"] = policy.rpartition("/")[2][:_LONGEST]
    rules = [
        rule
        for item in _items(asked_for.get("ipPermissions"))
        for source in _sources(item)
        if (rule := _rule(item, source)) is not None
    ]
    return {**out, "rules": rules[:200]} if rules else out


def _items(held: object) -> list[Mapping[str, Any]]:
    rows = held.get("items") if isinstance(held, Mapping) else held
    return [r for r in rows if isinstance(r, Mapping)] if isinstance(rows, list) else []


def _sources(item: Mapping[str, Any]) -> list[str]:
    names = {
        "ipRanges": "cidrIp",
        "ipv6Ranges": "cidrIpv6",
        "groups": "groupId",
        "prefixListIds": "prefixListId",
    }
    found = [r.get(name) for held, name in names.items() for r in _items(item.get(held))]
    return [f for f in found if isinstance(f, str)]


def _rule(item: Mapping[str, Any], source: str) -> dict[str, Any] | None:
    low, high = item.get("fromPort"), item.get("toPort")
    ports = "all"
    if isinstance(low, int) and isinstance(high, int) and low >= 0:
        ports = str(low) if low == high else f"{low}-{high}"
    return {
        "source": source[:_LONGEST],
        "ports": ports,
        "protocol": str(item.get("ipProtocol") or "all")[:20].replace("-1", "all"),
    }


async def count(where: str, days: float, options: Mapping[str, str]) -> dict[str, Any]:
    """Read every log below a folder or in a bucket."""
    sources = importlib.import_module("gva.ingest.sources")
    reading = importlib.import_module("gva.ingest.reader")
    fingerprints = importlib.import_module("gva.ingest.fingerprints")
    planner = importlib.import_module("gva.ingest.planner").KeyPlanner
    source = sources.source_for(where, SimpleNamespace(data_dir=".gva"), **options)
    await source.preflight()
    since = datetime.now(UTC) - timedelta(days=days)
    reader = reading.ObjectReader(reading.ByteBudget(reading.ReadLimits()))
    formats = fingerprints.FormatRegistry.default()
    out = Counts()
    async for ref in source.list(since, None):
        if not planner.key_in_window(ref.key, since, None):
            continue
        held = await reader.read(source, ref)
        if held.skipped:
            out.cut = True
            break
        if held.error or held.bomb_suspected or not (held.text or "").strip():
            out.unknown += 1
            continue
        out.cut = out.cut or held.truncated
        spec = formats.detect(fingerprints.Sample.from_decoded(held)).spec
        if spec is None or spec.name not in (_FLOW, _REQUESTS, _CHANGES):
            out.unknown += 1
            continue
        out.kinds.add(spec.name)
        for record in formats.compiled(spec.name).parser().parse(held.text):
            out.take(spec.name, record.fields)
    return out.shown()


def main() -> None:
    """Write the counts of the logs that the arguments name."""
    try:
        found = asyncio.run(count(sys.argv[1], float(sys.argv[2]), json.loads(sys.argv[3])))
    except (ImportError, AttributeError, TypeError) as exc:
        sys.exit(f"this is not a version of GVA that Stackweight knows ({exc})")
    sys.stdout.write(json.dumps(found))


if __name__ == "__main__":
    main()
