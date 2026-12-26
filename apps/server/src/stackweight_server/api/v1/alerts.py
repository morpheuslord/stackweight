"""A project's alerts: what to watch, where to say so, and what was raised."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Final

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field, PlainSerializer

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Email, StrictModel
from stackweight_server.db.models import Alert, AlertChannel, AlertDelivery, AlertRule
from stackweight_server.db.models.enums import (
    AlertChannelKind,
    AlertDeliveryStatus,
    AlertKind,
    AlertMoment,
)
from stackweight_server.services.alerts import AlertService, Told

router = APIRouter(tags=["alerts"])

Amount = Annotated[Decimal, Field(gt=0, le=1_000_000_000_000, max_digits=18, decimal_places=4)]
AmountOut = Annotated[Decimal, PlainSerializer(lambda v: f"{v.normalize():f}", return_type=str)]
ChannelName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]
Address = Annotated[str, Field(min_length=1, max_length=2048)]
Emails = Annotated[list[Email], Field(max_length=50)]
_FULL: Final[dict[int | str, dict[str, Any]]] = {
    409: {"description": "The project has as many as it can have"}
}
_THERE: Final[dict[int | str, dict[str, Any]]] = {
    409: {"description": "The project has this alert already, or as many as it can have"}
}


class AlertRuleIn(StrictModel):
    """What to watch, and the limit."""

    kind: AlertKind
    """``cost_rise``: the total goes up by more than ``amount`` in one step. ``budget``: it is
    over ``amount``. ``users``: the system holds fewer than ``amount`` users. ``first_limit``:
    another part breaks first. ``old_prices``: a price list is more than ``amount`` days old.
    ``scan_failed``: a scan could not be read or priced."""
    amount: Amount | None = None
    """Dollars a month, users or days. With ``users`` it can be left out: then it is the number
    the load definition asks for. ``first_limit`` and ``scan_failed`` take none."""
    percent: bool = False
    """With ``cost_rise``: ``amount`` is percent of the total before."""


class AlertRulePatchIn(StrictModel):
    """What to change. Changing the limit starts the alert afresh."""

    amount: Amount | None = None
    percent: bool | None = None
    enabled: bool | None = None


class AlertRuleOut(BaseModel):
    """A rule, and whether what it watches for is true now."""

    id: uuid.UUID
    kind: AlertKind
    amount: AmountOut | None
    percent: bool
    enabled: bool
    created_at: datetime
    open_since: datetime | None
    """When its open alert began; null while all is well."""
    open_title: str | None

    @classmethod
    def of(cls, rule: AlertRule, alert: Alert | None) -> AlertRuleOut:
        """Build from a rule and its open alert."""
        return cls(
            id=rule.id,
            kind=rule.kind,
            amount=rule.amount,
            percent=rule.percent,
            enabled=rule.enabled,
            created_at=rule.created_at,
            open_since=alert.opened_at if alert is not None else None,
            open_title=alert.title if alert is not None else None,
        )


class AlertChannelIn(StrictModel):
    """A place alerts go to."""

    kind: AlertChannelKind
    name: ChannelName
    emails: Emails = Field(default_factory=list)
    """With ``email``: members of the organisation."""
    url: Address | None = None
    """With ``slack`` and ``webhook``: an HTTPS address on the public internet. It is stored
    encrypted and never shown again."""


class AlertChannelPatchIn(StrictModel):
    """What to change; what is left out stays."""

    name: ChannelName | None = None
    emails: Emails | None = None
    url: Address | None = None
    enabled: bool | None = None
    new_signing_key: bool = False
    """With ``webhook``: replace the signing key. The old one stops at once."""


class AlertChannelOut(BaseModel):
    """A channel. Of an address only the host is shown."""

    id: uuid.UUID
    kind: AlertChannelKind
    name: str
    emails: list[str]
    host: str | None
    enabled: bool
    created_at: datetime

    @classmethod
    def of(cls, channel: AlertChannel) -> AlertChannelOut:
        """Build from a row; nothing sealed is in it."""
        return cls(
            id=channel.id,
            kind=channel.kind,
            name=channel.name,
            emails=channel.emails,
            host=channel.host,
            enabled=channel.enabled,
            created_at=channel.created_at,
        )


class AlertChannelSavedOut(BaseModel):
    """A channel, and its signing key when it is new. The key is shown only in this answer."""

    channel: AlertChannelOut
    signing_key: str | None


class AlertsOut(BaseModel):
    """A project's alerts."""

    rules: list[AlertRuleOut]
    channels: list[AlertChannelOut] | None
    """Where they go; null for somebody who may not change it."""
    can_change: bool
    mail: bool
    """Whether this server can send mail."""


class AlertDeliveryOut(BaseModel):
    """One message and how sending it went."""

    id: uuid.UUID
    channel: str
    receiver: str
    moment: AlertMoment
    status: AlertDeliveryStatus
    attempts: int
    created_at: datetime
    sent_at: datetime | None
    next_try_at: datetime | None
    """When it is tried again, while it waits."""
    error: str | None

    @classmethod
    def of(cls, row: AlertDelivery) -> AlertDeliveryOut:
        """Build from a row."""
        waits = row.status is AlertDeliveryStatus.PENDING
        return cls(
            id=row.id,
            channel=row.channel_name,
            receiver=row.receiver,
            moment=row.moment,
            status=row.status,
            attempts=row.attempts,
            created_at=row.created_at,
            sent_at=row.sent_at,
            next_try_at=row.next_try_at if waits else None,
            error=row.error,
        )


class AlertOut(BaseModel):
    """Something that was raised."""

    id: uuid.UUID
    kind: AlertKind
    title: str
    detail: str
    ending: str | None
    """How it ended; null while it is open."""
    scan_id: uuid.UUID | None
    scan_number: int | None
    opened_at: datetime
    closed_at: datetime | None
    deliveries: list[AlertDeliveryOut] | None
    """The messages about it; null for somebody who may not change the channels."""

    @classmethod
    def of(cls, told: Told) -> AlertOut:
        """Build from an alert with its messages."""
        alert = told.alert
        return cls(
            id=alert.id,
            kind=alert.kind,
            title=alert.title,
            detail=alert.detail,
            ending=alert.ending,
            scan_id=alert.scan_id,
            scan_number=told.scan,
            opened_at=alert.opened_at,
            closed_at=alert.closed_at,
            deliveries=[AlertDeliveryOut.of(d) for d in told.deliveries]
            if told.deliveries is not None
            else None,
        )


class AlertHistoryOut(BaseModel):
    """What was raised, the newest first."""

    alerts: list[AlertOut]
    next: uuid.UUID | None
    """Pass it as ``before`` for the next page."""


@router.get("/projects/{project_id}/alerts", summary="Read a project's alerts")
async def get_alerts(project_id: uuid.UUID, ctx: Context) -> AlertsOut:
    """Return what is watched, where it goes and what is open now (``scan.read``)."""
    found = await AlertService(ctx).overview(project_id)
    return AlertsOut(
        rules=[AlertRuleOut.of(r, found.open.get(r.id)) for r in found.rules],
        channels=[AlertChannelOut.of(c) for c in found.channels]
        if found.channels is not None
        else None,
        can_change=found.channels is not None,
        mail=found.mail,
    )


@router.get("/projects/{project_id}/alerts/history", summary="List what was raised")
async def get_history(
    project_id: uuid.UUID,
    ctx: Context,
    before: Annotated[uuid.UUID | None, Query(description="Start after this alert.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AlertHistoryOut:
    """Return the alerts there were, and how the messages about them went (``scan.read``)."""
    told, following = await AlertService(ctx).history(project_id, before, limit)
    return AlertHistoryOut(alerts=[AlertOut.of(t) for t in told], next=following)


@router.post(
    "/projects/{project_id}/alerts/rules",
    status_code=201,
    summary="Watch something",
    responses=_THERE,
)
async def create_rule(project_id: uuid.UUID, body: AlertRuleIn, ctx: Context) -> AlertRuleOut:
    """Add an alert (``project.settings.update``). It looks at the newest scan of ``main``."""
    service = AlertService(ctx)
    rule = await service.add_rule(project_id, body.kind, body.amount, percent=body.percent)
    return AlertRuleOut.of(rule, (await service.overview(project_id)).open.get(rule.id))


@router.patch("/alert-rules/{rule_id}", summary="Change an alert", responses=_THERE)
async def patch_rule(rule_id: uuid.UUID, body: AlertRulePatchIn, ctx: Context) -> AlertRuleOut:
    """Change the limit, or turn the alert on or off (``project.settings.update``)."""
    service = AlertService(ctx)
    rule = await service.change_rule(
        rule_id,
        amount=body.amount,
        percent=body.percent,
        enabled=body.enabled,
        given=frozenset(body.model_fields_set),
    )
    return AlertRuleOut.of(rule, (await service.overview(rule.project_id)).open.get(rule.id))


@router.delete("/alert-rules/{rule_id}", status_code=204, summary="Stop watching")
async def delete_rule(rule_id: uuid.UUID, ctx: Context) -> Response:
    """Remove an alert (``project.settings.update``). What it raised stays in the history."""
    await AlertService(ctx).delete_rule(rule_id)
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/alerts/channels",
    status_code=201,
    summary="Add a place alerts go to",
    responses=_FULL,
)
async def create_channel(
    project_id: uuid.UUID, body: AlertChannelIn, ctx: Context
) -> AlertChannelSavedOut:
    """Add mail, Slack or a webhook (``project.settings.update``). Every alert goes to each.

    The signing key of a webhook is in this answer and never again.
    """
    channel, key = await AlertService(ctx).add_channel(
        project_id, body.kind, body.name, emails=body.emails, url=body.url
    )
    return AlertChannelSavedOut(channel=AlertChannelOut.of(channel), signing_key=key)


@router.patch("/alert-channels/{channel_id}", summary="Change a place alerts go to")
async def patch_channel(
    channel_id: uuid.UUID, body: AlertChannelPatchIn, ctx: Context
) -> AlertChannelSavedOut:
    """Change a channel (``project.settings.update``)."""
    channel, key = await AlertService(ctx).change_channel(
        channel_id,
        name=body.name,
        emails=body.emails,
        url=body.url,
        enabled=body.enabled,
        new_key=body.new_signing_key,
    )
    return AlertChannelSavedOut(channel=AlertChannelOut.of(channel), signing_key=key)


@router.delete(
    "/alert-channels/{channel_id}", status_code=204, summary="Remove a place alerts go to"
)
async def delete_channel(channel_id: uuid.UUID, ctx: Context) -> Response:
    """Remove a channel and its address (``project.settings.update``)."""
    await AlertService(ctx).delete_channel(channel_id)
    return Response(status_code=204)


@router.post("/alert-channels/{channel_id}/test", summary="Send a test")
async def test_channel(channel_id: uuid.UUID, ctx: Context) -> list[AlertDeliveryOut]:
    """Send a test and wait for how it went (``project.settings.update``).

    A test that is not taken is no error of this request: ``status`` and ``error`` say why.
    """
    return [AlertDeliveryOut.of(row) for row in await AlertService(ctx).test(channel_id)]
