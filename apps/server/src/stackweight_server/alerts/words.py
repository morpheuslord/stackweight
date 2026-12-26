"""An alert as a mail, a Slack message and a JSON document."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from stackweight_server.db.models.enums import AlertKind, AlertMoment

__all__ = ["Message", "as_json", "as_mail", "as_slack", "signed"]

_SPACES: Final = re.compile(r"\s+")
_LONGEST_SUBJECT: Final = 200


@dataclass(frozen=True, slots=True)
class Message:
    """What one delivery says.

    Attributes:
        delivery_id: Tells a repeated message from a new one.
        moment: Whether it began, is over, or is a test.
        project: The project's name.
        project_id: Its id.
        url: Its page in the web app that shows more.
        title: What happened.
        detail: Why.
        ending: How it ended.
        kind: The rule behind it.
        alert_id: The alert; the same one when it begins and when it is over.
        facts: The figures.
        opened_at: When it began.
        closed_at: When it was over.
        scan: The number of the scan it is about.
        manage_url: Where the rules are.
    """

    delivery_id: uuid.UUID
    moment: AlertMoment
    project: str
    project_id: uuid.UUID
    url: str
    manage_url: str
    title: str
    detail: str = ""
    ending: str = ""
    kind: AlertKind | None = None
    alert_id: uuid.UUID | None = None
    facts: dict[str, str] | None = None
    opened_at: datetime | None = None
    closed_at: datetime | None = None
    scan: int | None = None


def _line(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def _heading(message: Message) -> str:
    over = "No longer: " if message.moment is AlertMoment.CLOSED else ""
    return f"{message.project}: {over}{_line(message.title)}"


def as_mail(message: Message) -> tuple[str, str]:
    """Return the subject and the text. Plain text only, so names stay names."""
    lines = [_line(message.title), ""]
    if message.moment is AlertMoment.CLOSED:
        lines = [f"This has ended: {_line(message.title)}", "", _line(message.ending), ""]
    elif message.detail:
        lines += [_line(message.detail), ""]
    lines += [f"See it: {message.url}", ""]
    lines.append(f"You get this because the alerts of {_line(message.project)} go to you. Change")
    lines.append(f"that under Alerts: {message.manage_url}")
    return _line(_heading(message))[:_LONGEST_SUBJECT], "\n".join(lines) + "\n"


def _slack(text: str) -> str:
    """Return text in which Slack finds no link, mention or formatting of its own."""
    plain = _line(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([*_~`@])", "\\1\u2060", plain)


def as_slack(message: Message) -> bytes:
    """Return the body for Slack and what takes the same, such as Mattermost."""
    said = message.ending if message.moment is AlertMoment.CLOSED else message.detail
    lines = [f"*{_slack(_heading(message))}*"]
    lines += [_slack(said)] if said else []
    lines.append(f"<{message.url}|See it in Stackweight>")
    body = {"text": "\n".join(lines), "unfurl_links": False}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def as_json(message: Message) -> bytes:
    """Return the document of the signed webhook."""

    def at(moment: datetime | None) -> str | None:
        return moment.isoformat() if moment is not None else None

    facts = {k: v for k, v in (message.facts or {}).items() if not k.endswith(("cause", "place"))}
    body = {
        "id": str(message.delivery_id),
        "type": "test" if message.moment is AlertMoment.TEST else f"alert.{message.moment.value}",
        "project": {"id": str(message.project_id), "name": message.project},
        "alert": {
            "id": str(message.alert_id) if message.alert_id is not None else None,
            "kind": message.kind.value if message.kind is not None else None,
            "title": _line(message.title),
            "detail": _line(message.detail),
            "ending": _line(message.ending) or None,
            "facts": facts,
            "scan": message.scan,
            "opened_at": at(message.opened_at),
            "closed_at": at(message.closed_at),
        },
        "url": message.url,
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def signed(key: str, body: bytes, at: datetime, delivery_id: uuid.UUID) -> dict[str, str]:
    """Return the headers that let a receiver check who sent a body, and when.

    The signature is HMAC-SHA256 with the channel's signing key over the time, a full stop and
    the body, so neither can be changed and an old message can be told from a new one.
    """
    stamp = str(int(at.timestamp()))
    digest = hmac.new(key.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {
        "X-Stackweight-Delivery": str(delivery_id),
        "X-Stackweight-Timestamp": stamp,
        "X-Stackweight-Signature": f"v1={digest}",
    }
