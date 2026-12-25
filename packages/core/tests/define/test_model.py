"""Reading answers: numbers, rates, sizes, choices."""

import pytest

from stackweight.define.model import (
    AnswerError,
    Choice,
    Question,
    Rate,
    check_answer,
    read_number,
    read_rate,
    read_several,
)
from stackweight.define.phrases import doing, happened, one_of, slug, unique


@pytest.mark.parametrize(
    ("text", "value"),
    [("25", 25), ("10,000", 10_000), ("1.5k", 1500), (" 2M ", 2e6), (".5", 0.5), ("3bn", 3e9)],
)
def test_numbers(text: str, value: float) -> None:
    assert read_number(text) == value


@pytest.mark.parametrize("text", ["", "many", "-3", "1e400", "nan", "9999999bn", "1 2 x"])
def test_what_is_no_number(text: str) -> None:
    with pytest.raises(AnswerError):
        read_number(text)


@pytest.mark.parametrize(
    ("text", "rate"),
    [
        ("50", Rate(50, "day")),
        ("3 an hour", Rate(3, "hour")),
        ("1.5k per day", Rate(1500, "day")),
        ("2/minute", Rate(2, "minute")),
        ("every hour", Rate(1, "hour")),
        ("every 5 minutes", Rate(12, "hour")),
        ("every 6 h", Rate(4, "day")),
        ("Daily", Rate(1, "day")),
        ("every 0.5 seconds", Rate(2, "second")),
    ],
)
def test_rates(text: str, rate: Rate) -> None:
    assert read_rate(text) == rate


@pytest.mark.parametrize("text", ["often", "every 0 minutes", "every week", "3 a fortnight"])
def test_what_is_no_rate(text: str) -> None:
    with pytest.raises(AnswerError):
        read_rate(text)


CHOICES = (Choice("media", "media"), Choice("db_primary", "db primary"))


def test_several_by_name_label_or_number() -> None:
    assert read_several("2, media, media", CHOICES) == ("db_primary", "media")
    assert read_several("nothing", CHOICES) == ()
    assert read_several("DB Primary", CHOICES) == ("db_primary",)
    with pytest.raises(AnswerError, match="not one of: media, db_primary"):
        read_several("cache", CHOICES)


def _question(kind: str, **more: object) -> Question:
    return Question("k", "Ask?", "Why.", kind, **more)  # type: ignore[arg-type]


def test_enter_takes_the_suggestion_or_leaves_an_optional_answer_open() -> None:
    assert check_answer(_question("number", suggestion="1,000"), " ") == "1,000"
    assert check_answer(_question("size", optional=True), "") == ""
    with pytest.raises(AnswerError, match="needs an answer"):
        check_answer(_question("number"), "")


@pytest.mark.parametrize(
    ("kind", "text", "kept"),
    [
        ("number", "10,000", "10000"),
        ("size", "1.5 TB", "1.5 TB"),
        ("size", "none", ""),
        ("text", "eu-west-1", "eu-west-1"),
        ("text", "Standard_D4s_v5", "Standard_D4s_v5"),
    ],
)
def test_what_is_kept(kind: str, text: str, kept: str) -> None:
    assert check_answer(_question(kind), text) == kept


@pytest.mark.parametrize(
    ("kind", "text"),
    [("size", "big"), ("text", "3"), ("text", "a,b=c"), ("text", "x\x1b[2J"), ("text", "x" * 90)],
)
def test_what_is_refused(kind: str, text: str) -> None:
    with pytest.raises(AnswerError):
        check_answer(_question(kind), text)


def test_sentences() -> None:
    names = {"api": "api", "add_photo": "AddPhoto"}
    assert doing("share_photo", names) == "Share a photo"
    assert doing("use_api", names) == "A request to api"
    assert doing("run_add_photo", names) == "A run of AddPhoto"
    assert doing("checkout", names) == "Checkout"
    assert happened("share_photo", names) == "a photo is shared"
    assert happened("send_message", names) == "a message is sent"
    assert happened("upload_image", names) == "an image is uploaded"
    assert happened("list_posts", names) == "posts are listed"
    assert happened("copy_file", names) == "a file is copied"
    assert happened("use_api", names) == "api is used"
    assert happened("run_api", names) == "api runs"
    assert happened("page_view", names) == "page view happens"
    assert one_of("share_photo", names) == "photo"
    assert one_of("use_api", names) == "request to api"
    assert one_of("list_posts", names) == "time posts are listed"


def test_names_for_the_load_file() -> None:
    assert slug("AddPhoto") == "add_photo"
    assert slug("shop/web-1") == "shop_web_1"
    assert slug("7up") == "n_7up"
    assert slug("***") == "work"
    assert unique("api", {"api", "api_2"}) == "api_3"
