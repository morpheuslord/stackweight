"""Questions, what the scan already answers, and what the answers come to."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from stackweight.errors import StackweightError
from stackweight.units import HOURS_PER_MONTH, Every, UnitError, parse_size

__all__ = [
    "NOTHING",
    "AnswerError",
    "Choice",
    "Question",
    "Rate",
    "check_answer",
    "read_number",
    "read_rate",
    "read_several",
    "short_number",
]

type Kind = Literal["number", "rate", "size", "choice", "several", "text"]

NOTHING: Final = "nothing"
"""The answer that says a part has no work, or uses nothing."""

_NUMBER: Final = re.compile(r"(\d[\d,_ ]*(?:\.\d+)?|\.\d+)\s*(k|m|bn|b)?", re.I)
_TIMES: Final[Mapping[str, float]] = {"": 1.0, "k": 1e3, "m": 1e6, "bn": 1e9, "b": 1e9}
_NAME: Final = re.compile(r"[A-Za-z][A-Za-z0-9._/ -]{0,79}")
_MOST: Final = 1e15
_RATE: Final = re.compile(
    r"(.+?)\s*(?:/|\ban?\b|\bper\b|\bevery\b)\s*(second|minute|hour|day|month)"
)
_INTERVAL: Final = re.compile(
    r"every\s+(?:(\d+(?:\.\d+)?)\s*)?(s|sec|second|m|min|minute|h|hour|d|day|month)s?", re.I
)
_UNITS: Final[Mapping[str, Every]] = {
    **{"s": "second", "sec": "second", "second": "second"},
    **{"m": "minute", "min": "minute", "minute": "minute"},
    **{"h": "hour", "hour": "hour", "d": "day", "day": "day", "month": "month"},
}
_SMALLER: Final[Mapping[Every, tuple[Every, float]]] = {
    "minute": ("hour", 60.0),
    "hour": ("day", 24.0),
    "day": ("month", HOURS_PER_MONTH / 24),
}
"""What an interval of several units is counted in: every 5 minutes is 12 an hour."""
_WORDS: Final[Mapping[str, tuple[float, Every]]] = {
    "hourly": (1.0, "hour"),
    "daily": (1.0, "day"),
    "weekly": (52 / 12, "month"),
    "monthly": (1.0, "month"),
}


class AnswerError(StackweightError):
    """An answer cannot be used. The message says what would be."""


@dataclass(frozen=True, slots=True)
class Choice:
    """One answer to choose.

    Attributes:
        value: What is stored and what a script gives.
        say: What a person reads.
    """

    value: str
    say: str


@dataclass(frozen=True, slots=True)
class Question:
    """One thing to fill in.

    Attributes:
        key: Its name for scripts, such as ``feed.times``.
        ask: The question.
        why: Why it is asked, in a sentence or two.
        kind: What an answer looks like.
        suggestion: The answer Enter gives, as it would be typed; ``None`` when there is no
            sensible one, and Enter then leaves the thing unknown.
        choices: What to choose from, for ``choice`` and ``several``.
        gap: What is missing, for a list of things to fill in: ``how busy feed is``.
        settled: The scan already answers it, so it is told and not asked.
        optional: It may stay unanswered.
    """

    key: str
    ask: str
    why: str
    kind: Kind
    suggestion: str | None = None
    choices: tuple[Choice, ...] = ()
    gap: str = ""
    settled: bool = False
    optional: bool = False

    def say(self, value: str) -> str:
        """Return an answer as a person reads it."""
        if self.kind == "several" and value != NOTHING:
            return ", ".join(self._said(v.strip()) for v in value.split(","))
        return self._said(value)

    def _said(self, value: str) -> str:
        return next((c.say for c in self.choices if c.value == value), value)


@dataclass(frozen=True, slots=True)
class Rate:
    """How often something happens."""

    value: float
    every: Every = field(default="day")


def read_number(text: str) -> float:
    """Read ``25``, ``10,000``, ``1.5k`` or ``2m``.

    Raises:
        AnswerError: It is not a number of zero or more.
    """
    match = _NUMBER.fullmatch(text.strip())
    if match is None:
        msg = f"{text.strip()[:40]!r} is not a number; try 25, 10,000 or 1.5k"
        raise AnswerError(msg)
    value = float(re.sub(r"[,_ ]", "", match[1])) * _TIMES[(match[2] or "").lower()]
    if value > _MOST:
        msg = f"{text.strip()[:40]} is more than anything here can count"
        raise AnswerError(msg)
    return value


def read_rate(text: str, every: Every = "day") -> Rate:
    """Read ``50``, ``3 an hour``, ``every 5 minutes`` or ``daily``.

    Args:
        text: The answer.
        every: What a plain number is counted in.

    Raises:
        AnswerError: It says no rate.
    """
    plain = " ".join(text.lower().split())
    if plain in _WORDS:
        return Rate(*_WORDS[plain])
    interval = _INTERVAL.fullmatch(plain)
    if interval is not None:
        unit = _UNITS[interval[2].lower()]
        count = float(interval[1] or 1)
        if count <= 0:
            msg = f"{text.strip()[:40]!r} is no interval"
            raise AnswerError(msg)
        if count == 1 or unit not in _SMALLER:
            return Rate(1 / count, unit)
        larger, holds = _SMALLER[unit]
        return Rate(holds / count, larger)
    match = _RATE.fullmatch(plain)
    if match is not None:
        return Rate(read_number(match[1]), _UNITS[match[2]])
    try:
        return Rate(read_number(plain), every)
    except AnswerError:
        msg = f"{text.strip()[:40]!r} says no rate; try 50, 3 an hour or every 5 minutes"
        raise AnswerError(msg) from None


def read_several(text: str, choices: Sequence[Choice]) -> tuple[str, ...]:
    """Read names or numbers from a list, such as ``1, 3`` or ``media, primary``.

    Raises:
        AnswerError: One of them is not on the list.
    """
    out: list[str] = []
    for part in (p.strip() for p in text.split(",")):
        if not part or part.lower() == NOTHING:
            continue
        out.append(_choose(part, choices))
    return tuple(dict.fromkeys(out))


def _choose(text: str, choices: Sequence[Choice]) -> str:
    if text.isdigit() and 1 <= int(text) <= len(choices):
        return choices[int(text) - 1].value
    for choice in choices:
        if text.lower() in (choice.value.lower(), choice.say.lower()):
            return choice.value
    known = ", ".join(c.value for c in choices)
    msg = f"{text[:60]!r} is not one of: {known}"
    raise AnswerError(msg)


def check_answer(question: Question, text: str) -> str:
    """Return an answer in the form it is kept in.

    Raises:
        AnswerError: It does not fit the question.
    """
    given = text.strip()
    if not given:
        if question.suggestion is not None or question.optional:
            return question.suggestion or ""
        msg = "it needs an answer"
        raise AnswerError(msg)
    match question.kind:
        case "number":
            return f"{read_number(given):.15g}"
        case "rate":
            read_rate(given)
        case "size":
            if given.lower() in (NOTHING, "none", "?"):
                return ""
            _size(given)
        case "choice":
            return _choose(given, question.choices)
        case "several":
            return ", ".join(read_several(given, question.choices)) or NOTHING
        case "text":
            if not _NAME.fullmatch(given):
                msg = f"{given[:40]!r} is not a name"
                raise AnswerError(msg)
    return given


def _size(text: str) -> None:
    try:
        parse_size(text.replace(" ", ""))
    except UnitError:
        msg = f"{text[:40]!r} is not a size; try 20GB or 1.5TB"
        raise AnswerError(msg) from None


def short_number(value: float) -> str:
    """Return a number as a person types it: ``200,000``, ``0.1``."""
    return f"{value:,.0f}" if value == int(value) else f"{value:.6g}"
