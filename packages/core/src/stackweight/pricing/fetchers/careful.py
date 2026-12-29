"""Read a price list piece by piece, so that a piece that fails costs nothing but itself.

A price list is a few hundred files or pages behind one name. Read in one go, one page that
fails after an hour loses the hour. :class:`CarefulPull` reads each piece (see
:class:`~stackweight.pricing.fetchers.base.PricePart`) into a compressed temporary file first and
passes its rows on once the piece is whole. A piece that breaks off is tried again after all the
others, from the page it stopped at where the list allows that, unless the provider refused it.
When several fail in a row the
whole list is left alone until the next round. What still fails after the last
round, and what the provider's list does not hold at all, is told in
:attr:`CarefulPull.outcomes`; the caller decides what stands in for it.

A piece whose ``version`` the caller already has is not read again.
"""

from __future__ import annotations

import gzip
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import IO, Final, Literal

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PartFetcher, PricePart, PriceRow
from stackweight.version import __version__

__all__ = ["CarefulPull", "PartOutcome", "part_key"]

ROUNDS: Final = 3
"""How often a piece is tried, with a pause before each round after the first."""
PAUSE_SECONDS: Final = 60.0
GIVE_UP_AFTER: Final = 3
"""Failures in a row after which the rest of a round is not asked for: the list is not answering,
and asking on would only add to its load."""
_NOT_ASKED: Final = "not asked for, since the price list had stopped answering"
_IN_MEMORY: Final = 8 * 1024 * 1024

type State = Literal["read", "unchanged", "empty", "failed"]


@dataclass(frozen=True, slots=True)
class PartOutcome:
    """What became of one piece of a price list.

    Attributes:
        service: The service.
        region: The region the piece is for; ``None`` when it holds all that was asked for.
        state: ``read``; ``unchanged`` when the provider has published no other edition since;
            ``empty`` when the list answered without a price; ``failed``.
        rows: How many rows were passed on.
        version: The edition read, to give as ``known`` next time.
        error: Why a piece failed.
    """

    service: str
    region: str | None
    state: State
    rows: int = 0
    version: str | None = None
    error: str | None = None


def part_key(service: str, region: str | None) -> str:
    """Return the name a piece goes by in ``known``."""
    return f"{service}|{region or '*'}"


@dataclass(slots=True)
class _Reading:
    part: PricePart
    store: IO[bytes]
    rows: int = 0
    resume_from: str | None = None
    error: str = ""


class CarefulPull:
    """The rows of every piece that could be read whole.

    Iterate it once, then look at :attr:`outcomes`.

    Args:
        fetcher: Gives the pieces of each service.
        services: The services to read.
        regions: The regions to read; all when ``None``.
        known: The ``version`` of each piece the caller has, by :func:`part_key`.
        rounds: How often a piece is tried.
        pause_s: The wait before the second round; each later one doubles it.
        sleep: Called to wait; injected so tests do not sleep.
    """

    def __init__(
        self,
        fetcher: PartFetcher,
        services: Iterable[str],
        regions: set[str] | None,
        *,
        known: Mapping[str, str] | None = None,
        rounds: int = ROUNDS,
        pause_s: float = PAUSE_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Keep the settings; nothing is read until iteration."""
        self._fetcher = fetcher
        self._services = sorted(services)
        self._regions = regions
        self._known = dict(known or {})
        self._rounds = rounds
        self._pause = pause_s
        self._sleep = sleep
        self._failures = 0
        self.outcomes: list[PartOutcome] = []

    def __iter__(self) -> Iterator[PriceRow]:
        """Yield the rows of each piece once it is whole."""
        services = list(self._services)
        waiting: list[_Reading] = []
        unlisted: dict[str, str] = {}
        try:
            for turn in range(self._rounds):
                if turn:
                    if not services and not waiting:
                        break
                    self._sleep(self._pause * 2 ** (turn - 1))
                retry, waiting = waiting, []
                unlisted = {}
                self._failures = 0
                for reading in retry:
                    yield from self._read(reading, waiting)
                for service in services:
                    if self._silent:
                        unlisted[service] = _NOT_ASKED
                        continue
                    try:
                        parts = self._fetcher.parts(service, self._regions)
                    except (FetchError, httpx.HTTPError) as exc:
                        self._failures += 1
                        error = str(exc) or type(exc).__name__
                        if getattr(exc, "final", False):
                            self._note(PartOutcome(service, None, "failed", error=error))
                        else:
                            unlisted[service] = error
                        continue
                    if not parts:
                        self._note(PartOutcome(service, None, "empty"))
                    for part in parts:
                        yield from self._start(part, waiting)
                services = list(unlisted)
            for service, error in unlisted.items():
                self._note(PartOutcome(service, None, "failed", error=error))
            for reading in waiting:
                part = reading.part
                self._note(PartOutcome(part.service, part.region, "failed", error=reading.error))
        finally:
            for reading in waiting:
                reading.store.close()

    @property
    def _silent(self) -> bool:
        return self._failures >= GIVE_UP_AFTER

    def _note(self, outcome: PartOutcome) -> None:
        self.outcomes.append(outcome)

    def _start(self, part: PricePart, waiting: list[_Reading]) -> Iterator[PriceRow]:
        version = f"{__version__} {part.version}" if part.version else None
        if version and self._known.get(part_key(part.service, part.region)) == version:
            self._note(PartOutcome(part.service, part.region, "unchanged", version=version))
            return
        yield from self._read(_Reading(part, _store()), waiting)

    def _read(self, reading: _Reading, waiting: list[_Reading]) -> Iterator[PriceRow]:
        """Fill the piece's store; pass the rows on when it is whole, or let it wait its turn."""
        part = reading.part
        if self._silent:
            reading.error = reading.error or _NOT_ASKED
            waiting.append(reading)
            return
        if not part.resumable or reading.resume_from is None:
            reading.store.close()
            reading.store, reading.rows, reading.resume_from = _store(), 0, None
        try:
            # Members of a gzip file may follow one another, so a later read adds one more.
            with gzip.GzipFile(fileobj=reading.store, mode="ab", compresslevel=1) as out:
                for row in part.read(reading.resume_from):
                    out.write(row.model_dump_json().encode() + b"\n")
                    reading.rows += 1
        except (FetchError, httpx.HTTPError) as exc:
            self._failures += 1
            reading.error = str(exc) or type(exc).__name__
            reading.resume_from = getattr(exc, "resume_from", None)
            if getattr(exc, "final", False):
                reading.store.close()
                self._note(PartOutcome(part.service, part.region, "failed", error=reading.error))
            else:
                waiting.append(reading)
            return
        self._failures = 0
        with reading.store as store:
            store.seek(0)
            with gzip.GzipFile(fileobj=store, mode="rb") as rows:
                for line in rows:
                    yield PriceRow.model_validate_json(line)
        version = f"{__version__} {part.version}" if part.version else None
        state: State = "read" if reading.rows else "empty"
        self._note(PartOutcome(part.service, part.region, state, reading.rows, version))


def _store() -> IO[bytes]:
    return tempfile.SpooledTemporaryFile(max_size=_IN_MEMORY)  # closed when read
