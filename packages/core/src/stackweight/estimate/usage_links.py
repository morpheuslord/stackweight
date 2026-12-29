"""Follows what resources write to the log group, bucket or key it goes to, for worked-out usage.

A log group, a bucket of logs and an encryption key have no use of their own: it comes from what
sends logs there, writes files there or encrypts with it. Once each of those has a figure, given
or worked out (:mod:`stackweight.estimate.worked_out`), the figures at this end follow:

- **Log groups** take in what functions, flow logs and trails send, and keep it for their
  retention, compressed. Functions and flow logs pay for the intake themselves.
- **Buckets** take in the files of trails, AWS Config, exported findings, flow logs, delivery
  streams and the access logs of other buckets, until their lifecycle rule deletes them.
- **Keys** are asked for once for each file written with them, and once for each object of a
  bucket that uses them, or a hundredth of that with an S3 Bucket Key.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from stackweight.estimate.derived import (
    DAYS_PER_MONTH,
    LOG_COMPRESSION_RATIO,
    LOG_INGESTED_KEY,
    LOG_STORED_KEY,
    UsageTargets,
    as_number,
    attribute,
    months_kept,
)
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.estimate.storage_growth import STORED_KEY
from stackweight.estimate.worked_out import Finding, Link
from stackweight.models.resource import Resource

__all__ = ["usage_links"]

SENT_KEY: Final = "sent_log_bytes_per_month"
DELIVERED_BYTES: Final = "delivered_log_bytes_per_month"
DELIVERED_OBJECTS: Final = "delivered_log_objects_per_month"
PUT_KEY: Final = "put_requests_per_month"
GET_KEY: Final = "get_requests_per_month"
REQUESTS_KEY: Final = "requests_per_month"

ACCESS_LOG_BYTES: Final = 600.0
"""Bytes of one line in an S3 server access log; an assumption."""
BUCKET_KEY_SHARE: Final = 0.01
"""Requests to KMS that are left with an S3 Bucket Key: AWS says it saves up to 99%."""
OTHER_KEY_USE: Final = {"mid": 1000.0, "low": 0.0, "high": 100_000.0}
"""Requests a month assumed for a disk, a log group or another resource that uses a key."""

_LOGS_PAGE: Final = "https://aws.amazon.com/cloudwatch/pricing/"
_S3_PAGE: Final = "https://aws.amazon.com/s3/pricing/"
_KMS_PAGE: Final = "https://aws.amazon.com/kms/pricing/"
_ACCESS_LOGS_PAGE: Final = "https://docs.aws.amazon.com/AmazonS3/latest/userguide/ServerLogs.html"
_LOG_SENDERS: Final = {"aws_cloudtrail": "cloud_watch_logs_group_arn"}
"""What sends logs to a group that pays for taking them in, and where it names the group."""
_BUCKET_OF: Final = {
    "aws_cloudtrail": "s3_bucket_name",
    "aws_config_delivery_channel": "s3_bucket_name",
    "aws_guardduty_publishing_destination": "destination_arn",
    "aws_flow_log": "log_destination",
    "aws_kinesis_firehose_delivery_stream": "extended_s3_configuration.bucket_arn",
}
"""What writes files to a bucket, and where it names the bucket."""
_KEY: Final = "aws_kms_key"
_BUCKET: Final = "aws_s3_bucket"
_GROUP: Final = "aws_cloudwatch_log_group"
_REFERENCE: Final = re.compile(r"\$\{([^{}]+?)\.(?:arn|id|name|bucket|key_id)\}")

type Ends = dict[str, float]
"""A figure at each end that is worked out."""


def usage_links(graph: EstimateGraph, targets: UsageTargets, month: int) -> list[Link]:
    """Return what follows the links of ``graph``, for the month of its life that is priced."""
    return [_LogGroups(graph, targets, month), _Buckets(graph, month), _Keys(graph)]


class _Names:
    """Finds the resource of one type that a setting names, by reference, name or ARN."""

    def __init__(self, graph: EstimateGraph, type_: str, name: str | None = None) -> None:
        self._type = type_
        self._known: set[str] = set()
        self._named: dict[str, str | None] = {}
        for address, resource in graph.resources.items():
            if resource.type != type_ or resource.mode == "data":
                continue
            self._known.add(address)
            written = attribute(resource, name) if name is not None else None
            if isinstance(written, str):
                # Two of the same name: neither is meant for certain.
                self._named[written] = None if written in self._named else address

    def __bool__(self) -> bool:
        return bool(self._known)

    def find(self, value: object, asker: Resource) -> str | None:
        """Return the address of what ``value`` in the settings of ``asker`` names."""
        if not isinstance(value, str):
            return None
        if (reference := _REFERENCE.search(value)) is not None:
            # Within a module, a reference is to a resource of the same module.
            module = asker.address[: asker.address.rfind(f"{asker.type}.")]
            places = (f"{module}{reference[1]}", reference[1])
            return next((place for place in places if place in self._known), None)
        name = value.split(":::", 1)[-1].split("/", 1)[0] if ":::" in value else value
        if ":log-group:" in name:
            name = name.split(":log-group:", 1)[1].removesuffix(":*")
        return self._named.get(name)


def _at(resource: Resource, path: str) -> object:
    """Return a setting as the code has it, a reference included; ``a.b`` is in block ``a``."""
    first, *rest = path.split(".")
    given = resource.attributes.get(first)
    value: Any = given.value if given is not None else None
    for name in rest:
        block = value[0] if isinstance(value, list) and value else value
        value = block.get(name) if isinstance(block, Mapping) else None
    return value


def _managed(graph: EstimateGraph, types: Iterable[str]) -> Iterable[Resource]:
    wanted = frozenset(types)
    return [r for r in graph.resources.values() if r.type in wanted and r.mode != "data"]


class _LogGroups:
    """Log groups, and what sends logs to each."""

    def __init__(self, graph: EstimateGraph, targets: UsageTargets, month: int) -> None:
        self._targets = targets
        self._month = month
        self._senders: dict[str, list[str]] = {}
        groups = _Names(graph, _GROUP, "name")
        for resource in _managed(graph, _LOG_SENDERS) if groups else ():
            group = groups.find(_at(resource, _LOG_SENDERS[resource.type]), resource)
            if group is not None:
                self._senders.setdefault(group, []).append(resource.address)

    def __call__(self, at: Mapping[str, UsageMap], found: set[tuple[str, str]]) -> list[Finding]:
        out: list[Finding] = []
        for address, resource in self._targets.logs:
            writers = self._targets.log_writers.get(address, [])
            senders = self._senders.get(address, [])
            taken = _sum(at, [address], LOG_INGESTED_KEY)
            paid = _sum(at, writers, LOG_INGESTED_KEY)
            sent = _sum(at, senders, SENT_KEY)
            if taken is not None and (address, LOG_INGESTED_KEY) not in found:
                continue  # given, so what follows from it is worked out already
            if taken is None:
                if paid is None or sent is None or not (writers or senders):
                    continue
                taken = sent
                out.append(
                    _finding(address, LOG_INGESTED_KEY, sent, f"What {_list(senders)} sends")
                    if senders
                    else _finding(
                        address,
                        LOG_INGESTED_KEY,
                        sent,
                        "What it takes in is counted where it is written",
                    )
                )
            days = as_number(attribute(resource, "retention_in_days"))
            if days is None or _sum(at, [address], LOG_STORED_KEY) is not None:
                continue
            months = months_kept(self._month, days / DAYS_PER_MONTH if days > 0 else math.inf)
            held = {
                end: (value + (paid or {}).get(end, 0.0)) * months * LOG_COMPRESSION_RATIO
                for end, value in taken.items()
            }
            time = f"for {days:g} days" if days > 0 else "for ever, as no retention is set"
            reason = f"What it takes in is kept {time}, compressed to 15% of its size"
            out.append(_finding(address, LOG_STORED_KEY, held, reason))
        return out


class _Buckets:
    """Buckets that logs are written to, and for how long they stay."""

    def __init__(self, graph: EstimateGraph, month: int) -> None:
        self._month = month
        self._writers: dict[str, list[str]] = {}
        self._logged: dict[str, list[str]] = {}
        self._days: dict[str, float] = {}
        buckets = _Names(graph, _BUCKET, "bucket")
        if not buckets:
            return
        for resource in _managed(graph, _BUCKET_OF):
            bucket = buckets.find(_at(resource, _BUCKET_OF[resource.type]), resource)
            if bucket is not None:
                self._writers.setdefault(bucket, []).append(resource.address)
        for resource in _managed(graph, [_BUCKET, "aws_s3_bucket_logging"]):
            inline = resource.type == _BUCKET
            source = resource.address if inline else buckets.find(_at(resource, "bucket"), resource)
            path = "logging.target_bucket" if inline else "target_bucket"
            target = buckets.find(_at(resource, path), resource)
            if source is not None and target is not None and source != target:
                self._logged.setdefault(target, []).append(source)
        for resource in _managed(graph, [_BUCKET, "aws_s3_bucket_lifecycle_configuration"]):
            inline = resource.type == _BUCKET
            bucket = resource.address if inline else buckets.find(_at(resource, "bucket"), resource)
            days = _expires(attribute(resource, "lifecycle_rule" if inline else "rule"))
            if bucket is not None and days is not None:
                self._days[bucket] = days

    def __call__(self, at: Mapping[str, UsageMap], _: set[tuple[str, str]]) -> list[Finding]:
        out: list[Finding] = []
        for bucket in sorted(self._writers.keys() | self._logged.keys()):
            writers, logged = self._writers.get(bucket, []), self._logged.get(bucket, [])
            written = _sum(at, writers, DELIVERED_BYTES)
            files = _sum(at, writers, DELIVERED_OBJECTS)
            lines = _sum(at, logged, PUT_KEY, GET_KEY)
            if written is None or files is None:
                continue
            if not writers:
                reason = (
                    "S3 charges for keeping the access logs it writes here, not for writing them"
                )
                out.append(_finding(bucket, PUT_KEY, files, reason, _ACCESS_LOGS_PAGE))
            else:
                reason = f"One request for each file: the logs of {_list(writers)}"
                out.append(_finding(bucket, PUT_KEY, files, reason))
            out.append(_finding(bucket, GET_KEY, files, "Assumed: each file is read once"))
            if lines is None:
                continue
            days = self._days.get(bucket)
            months = months_kept(self._month, days / DAYS_PER_MONTH if days else math.inf)
            held = {end: (written[end] + lines[end] * ACCESS_LOG_BYTES) * months for end in written}
            named = [f"the logs of {_list(writers)}"] if writers else []
            named += [f"a line of 600 bytes for each request to {_list(logged)}"] if logged else []
            what, time = " and ".join(named), f"for {days:g} days" if days else "for ever"
            out.append(_finding(bucket, STORED_KEY, held, f"Holds {what}, kept {time}"))
        return out


class _Keys:
    """Encryption keys, and what asks for them."""

    def __init__(self, graph: EstimateGraph) -> None:
        self._files: dict[str, list[str]] = {}
        self._buckets: dict[str, list[tuple[str, float]]] = {}
        self._others: dict[str, list[str]] = {}
        keys = _Names(graph, _KEY)
        if not keys:
            return
        buckets = _Names(graph, _BUCKET, "bucket")
        for resource in graph.resources.values():
            if resource.mode == "data" or resource.provider != "aws":
                continue
            for key in _keys_named(resource, keys):
                if resource.type in _BUCKET_OF:
                    self._files.setdefault(key, []).append(resource.address)
                    continue
                bucket = _encrypted(resource, buckets)
                if bucket is not None:
                    self._buckets.setdefault(key, []).append(bucket)
                elif resource.type not in ("aws_kms_alias", "aws_kms_grant", "aws_kms_key_policy"):
                    self._others.setdefault(key, []).append(resource.address)

    def __call__(self, at: Mapping[str, UsageMap], _: set[tuple[str, str]]) -> list[Finding]:
        out: list[Finding] = []
        for key in sorted(self._files.keys() | self._buckets.keys() | self._others.keys()):
            files, others = self._files.get(key, []), self._others.get(key, [])
            asked = _sum(at, files, DELIVERED_OBJECTS)
            if asked is None:
                continue
            buckets = self._buckets.get(key, [])
            objects = [(_sum(at, [bucket], PUT_KEY, GET_KEY), share) for bucket, share in buckets]
            if any(count is None for count, _ in objects):
                continue
            total = {
                end: value
                + math.fsum(count[end] * share for count, share in objects if count is not None)
                + len(others) * OTHER_KEY_USE[end]
                for end, value in asked.items()
            }
            named = [f"each file that {_list(files)} writes"] if files else []
            named += [f"the objects of {_list([b for b, _ in buckets])}"] if buckets else []
            named += [f"an assumed 1,000 a month for {_list(others)}"] if others else []
            reason = f"Requests for {', '.join(named)}"
            out.append(_finding(key, REQUESTS_KEY, total, reason, _KMS_PAGE))
        return out


def _keys_named(resource: Resource, keys: _Names) -> list[str]:
    """Return the keys that any setting of a resource refers to."""
    found: set[str] = set()
    for given in resource.attributes.values():
        text = given.value if isinstance(given.value, str) else json.dumps(given.value)
        if _KEY not in text:
            continue
        for reference in _REFERENCE.finditer(text):
            key = keys.find(reference[0].replace('\\"', '"'), resource)
            if key is not None and key != resource.address:
                found.add(key)
    return sorted(found)


def _encrypted(resource: Resource, buckets: _Names) -> tuple[str, float] | None:
    """Return the bucket whose encryption a resource sets, and the share of requests that ask."""
    if resource.type == "aws_s3_bucket_server_side_encryption_configuration":
        bucket, rule = buckets.find(_at(resource, "bucket"), resource), "rule.bucket_key_enabled"
    elif resource.type == _BUCKET:
        bucket = resource.address
        rule = "server_side_encryption_configuration.rule.bucket_key_enabled"
    else:
        return None
    return (bucket, BUCKET_KEY_SHARE if _at(resource, rule) is True else 1.0) if bucket else None


def _expires(rules: object) -> float | None:
    """Return after how many days a lifecycle rule for the whole bucket deletes its objects."""
    days: list[float] = []
    for rule in rules if isinstance(rules, list) else ():
        if not isinstance(rule, Mapping):
            continue
        if rule.get("status", "Enabled") != "Enabled" or rule.get("enabled", True) is False:
            continue
        expiry = rule.get("expiration")
        block = expiry[0] if isinstance(expiry, list) and expiry else expiry
        after = as_number(block.get("days")) if isinstance(block, Mapping) else None
        if after:
            days.append(after)
    return max(days, default=None)


def _sum(at: Mapping[str, UsageMap], addresses: Sequence[str], *keys: str) -> Ends | None:
    """Return the sum of figures over resources at each end, or ``None`` when one is missing."""
    out: Ends = {}
    for end, usage in at.items():
        values = [as_number(usage.get(a, {}).get(key)) for a in addresses for key in keys]
        known = [value for value in values if value is not None]
        if len(known) < len(values):
            return None
        out[end] = math.fsum(known)
    return out


def _list(addresses: Sequence[str]) -> str:
    """Name up to three resources in a sentence."""
    if len(addresses) > 3:
        return f"{', '.join(addresses[:2])} and {len(addresses) - 2} more"
    return " and ".join((", ".join(addresses[:-1]), addresses[-1]) if addresses[1:] else addresses)


def _finding(
    address: str, key: str, ends: Ends, reason: str, reference: str | None = None
) -> Finding:
    mid = ends["mid"]
    page = _LOGS_PAGE if key in (LOG_INGESTED_KEY, LOG_STORED_KEY) else _S3_PAGE
    return Finding(
        address=address,
        key=key,
        mid=mid,
        low=min(ends.get("low", mid), mid),
        high=max(ends.get("high", mid), mid),
        reason=reason,
        reference=reference or page,
    )
