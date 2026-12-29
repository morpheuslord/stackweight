"""Sets of ports, so that several rules in a row can be laid over each other.

What gets through a firewall and then through a subnet's rules is what both let in:
``firewall & subnet``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Self

__all__ = ["EVERY_PORT", "NO_PORT", "Ports", "answered"]

type Span = tuple[str, int, int]

_LAST: Final = 65_535


def _merged(spans: Iterable[Span]) -> tuple[Span, ...]:
    out: list[Span] = []
    for protocol, low, high in sorted(spans):
        if low > high:
            continue
        if out and out[-1][0] == protocol and low <= out[-1][2] + 1:
            out[-1] = (protocol, out[-1][1], max(high, out[-1][2]))
        else:
            out.append((protocol, low, high))
    return tuple(out)


@dataclass(frozen=True, slots=True)
class Ports:
    """TCP and UDP ports. Every other protocol is left out: nobody signs in over ping.

    Attributes:
        spans: Protocol, first and last port; in order, and none touches another.
    """

    spans: tuple[Span, ...] = ()

    @classmethod
    def of(cls, protocol: str, ports: str) -> Self:
        """Return the ports of a rule: ``of("tcp", "80-90")``, ``of("all", "all")``."""
        names = ("tcp", "udp") if protocol == "all" else (protocol,)
        out: list[Span] = []
        for name in names:
            if name not in ("tcp", "udp"):
                continue
            for part in ports.split(","):
                low, _, high = part.strip().partition("-")
                if low == "all":
                    out.append((name, 0, _LAST))
                elif low.isdigit() and (high or low).isdigit():
                    out.append((name, int(low), min(int(high or low), _LAST)))
        return cls(_merged(out))

    @classmethod
    def read(cls, text: str) -> Self:
        """Return the ports that :meth:`text` wrote: ``22, 80-90, udp 53``."""
        out: list[Span] = []
        for part in text.split(","):
            word = part.strip()
            if word == "all":
                return cls(EVERY_PORT.spans)
            protocol, _, ports = word.rpartition(" ")
            out.extend(Ports.of(protocol or "tcp", ports).spans)
        return cls(_merged(out))

    def __bool__(self) -> bool:
        """Whether there is any port."""
        return bool(self.spans)

    def __or__(self, other: Ports) -> Ports:
        """Return the ports of either."""
        return Ports(_merged((*self.spans, *other.spans)))

    def __and__(self, other: Ports) -> Ports:
        """Return the ports of both."""
        return Ports(
            _merged(
                (one, max(low, first), min(high, last))
                for one, low, high in self.spans
                for two, first, last in other.spans
                if one == two
            )
        )

    def __sub__(self, other: Ports) -> Ports:
        """Return the ports that ``other`` does not have."""
        left = list(self.spans)
        for protocol, first, last in other.spans:
            cut: list[Span] = []
            for one, low, high in left:
                if one != protocol:
                    cut.append((one, low, high))
                    continue
                cut += [(one, low, min(high, first - 1)), (one, max(low, last + 1), high)]
            left = [s for s in cut if s[1] <= s[2]]
        return Ports(_merged(left))

    def text(self) -> str:
        """Return the ports in words: ``22, 80-90, udp 53``, or ``all``."""
        if self == EVERY_PORT:
            return "all"
        out = []
        for protocol, low, high in self.spans:
            shown = "all" if (low, high) == (0, _LAST) else f"{low}-{high}" if low < high else low
            out.append(f"udp {shown}" if protocol == "udp" else f"{shown}")
        if out == ["all"]:
            return "tcp all"
        return ", ".join(out)


NO_PORT: Final = Ports()
EVERY_PORT: Final = Ports((("tcp", 0, _LAST), ("udp", 0, _LAST)))


def answered(asked: Ports, back: Ports) -> tuple[Ports, Ports]:
    """Return the ports of ``asked`` that get every reply, and those that may lose some.

    A reply goes to a port of the visitor from 1024 up, over the same protocol.

    Args:
        asked: The ports that let a visitor in.
        back: The ports that let replies out.
    """
    sure, maybe = NO_PORT, NO_PORT
    for protocol in ("tcp", "udp"):
        replies = Ports(((protocol, 1024, _LAST),))
        ports = asked & Ports(((protocol, 0, _LAST),))
        if not replies - back:
            sure |= ports
        elif replies & back:
            maybe |= ports
    return sure, maybe
