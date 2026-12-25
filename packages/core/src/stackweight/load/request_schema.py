"""The ``request`` part of an action: what happens to one request, step by step.

A request is worked on somewhere (compute), pulls and stores data over the network, waits for
answers and is sent back. Each of those costs money and takes capacity, so a definition can
spell them out once, in order, instead of adding them up by hand.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stackweight.load.services_schema import Bytes, Milliseconds
from stackweight.load.targets_schema import Target

__all__ = ["RequestDef", "StepDef", "StepKind"]

type StepKind = Literal[
    "compute",
    "cache_read",
    "cache_write",
    "db_read",
    "db_write",
    "object_get",
    "object_put",
    "queue_message",
    "function",
    "call",
    "scan",
    "push_notification",
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StepDef(_Model):
    """One step of a request.

    Attributes:
        do: What the step does. ``compute`` is work on the CPU; ``call`` is a request to
            another service; ``function`` runs another function; ``scan`` is a query billed
            by the data it reads; the others are the operations of the same name.
        to: What it uses, named as in the relations. Compute runs where the request is handled
            when it is not given; every other step needs it.
        time: CPU time, for ``compute``.
        send: Bytes sent to it, per call.
        receive: Bytes it sends back, per call.
        scan: Bytes the query reads, for ``scan``.
        times: How many times the step runs per request.
        share: The part of requests that run it (0.2 for a cache that misses one in five).
        wait: How long the request waits for one answer.
        alongside: It runs at the same time as the step before it, not after it.
        via: A gateway its traffic goes through. A NAT gateway is found from the subnet's
            route table when the step leaves the cloud, so this is rarely needed.
        on_miss: The step only runs when a cache misses, so ``share`` is the usual miss
            ratio; while a simulated cache is cold it runs for every request.
        label: The name shown.
    """

    do: StepKind
    to: Target | None = None
    time: Milliseconds | None = None
    send: Bytes | None = None
    receive: Bytes | None = None
    scan: Bytes | None = None
    times: Annotated[float, Field(ge=0, le=100_000)] = 1.0
    share: Annotated[float, Field(ge=0, le=1)] = 1.0
    wait: Milliseconds | None = None
    alongside: bool = False
    via: Target | None = None
    on_miss: bool = False
    label: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _fits(self) -> Self:
        if self.do == "compute":
            if self.time is None:
                msg = "a compute step needs 'time', such as 12ms"
                raise ValueError(msg)
            if any(v is not None for v in (self.send, self.receive, self.wait, self.via)):
                msg = "a compute step takes 'time', not 'send', 'receive', 'wait' or 'via'"
                raise ValueError(msg)
        else:
            if self.to is None:
                msg = f"a {self.do} step needs 'to'"
                raise ValueError(msg)
            if self.time is not None:
                msg = "'time' is CPU time for a compute step; use 'wait' for time spent waiting"
                raise ValueError(msg)
        if (self.do == "scan") != (self.scan is not None):
            msg = "'scan' gives the bytes a scan step reads, and a scan step needs it"
            raise ValueError(msg)
        return self


class RequestDef(_Model):
    """What one request does, from the client and back.

    Attributes:
        path: What the request passes through before it is handled, from the client inwards
            (a CDN, a load balancer). Empty when clients reach the handler directly.
        at: Where it is handled. Not given for an action with ``runs_on``, which is handled
            there.
        body: Bytes the client sends.
        reply: Bytes sent back to the client.
        memory: Memory the handler holds for one request while it runs.
        steps: What the handler does, in order.
    """

    path: list[Target] = Field(default_factory=list, max_length=10)
    at: Target | None = None
    body: Bytes = 0.0
    reply: Bytes = 0.0
    memory: Bytes | None = None
    steps: list[StepDef] = Field(min_length=1, max_length=100)
