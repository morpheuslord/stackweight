from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import httpx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PartFetcher, PricePart, PriceRow
from stackweight.pricing.fetchers.careful import CarefulPull, part_key


def row(service: str, sku: str, region: str = "r1") -> PriceRow:
    return PriceRow(
        provider="aws",
        service=service,
        sku=sku,
        region=region,
        unit="Hrs",
        usd_per_unit=Decimal("0.1"),
        term="on_demand",
        attributes={},
        effective_from=date(2026, 12, 1),
    )


class Pages:
    """Three pages a service; ``fails`` says how often a page breaks off before it answers."""

    provider = "aws"

    def __init__(self, fails: dict[tuple[str, int], int], *, resumable: bool = True) -> None:
        self.fails = dict(fails)
        self.resumable = resumable
        self.asked: list[tuple[str, int]] = []
        self.unlisted: dict[str, int] = {}
        self.version: str | None = None

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        if self.unlisted.get(service, 0):
            self.unlisted[service] -= 1
            raise FetchError(f"no index of {service}")
        if service == "Nothing":
            return []

        def read(at: str | None) -> Iterator[PriceRow]:
            for page in range(int(at or 0), 3):
                self.asked.append((service, page))
                if self.fails.get((service, page), 0):
                    self.fails[service, page] -= 1
                    raise FetchError("page broke off", resume_from=str(page))
                if service != "Empty":
                    yield row(service, f"p{page}")

        return [PricePart(service, None, read, self.version, resumable=self.resumable)]


def pull(fetcher: Pages, *services: str, **more: object) -> tuple[list[str], CarefulPull]:
    waits: list[float] = []
    careful = CarefulPull(fetcher, services, None, sleep=waits.append, **more)  # type: ignore[arg-type]
    return [f"{r.service}/{r.sku}" for r in careful], careful


def states(careful: CarefulPull) -> dict[str, str]:
    return {o.service: o.state for o in careful.outcomes}


def test_a_page_that_fails_is_asked_for_again_after_the_others_and_no_row_comes_twice():
    pages = Pages({("A", 1): 1})
    assert isinstance(pages, PartFetcher)
    rows, careful = pull(pages, "A", "B")
    assert rows == ["B/p0", "B/p1", "B/p2", "A/p0", "A/p1", "A/p2"]
    assert pages.asked.count(("A", 0)) == 1
    assert states(careful) == {"A": "read", "B": "read"}


def test_a_list_that_cannot_go_on_starts_over():
    pages = Pages({("A", 2): 1}, resumable=False)
    rows, _ = pull(pages, "A")
    assert rows == ["A/p0", "A/p1", "A/p2"]
    assert pages.asked.count(("A", 0)) == 2


def test_a_service_that_keeps_failing_passes_no_row_on_and_costs_only_itself():
    rows, careful = pull(Pages({("A", 2): 99}), "A", "B")
    assert rows == ["B/p0", "B/p1", "B/p2"]
    failed = next(o for o in careful.outcomes if o.service == "A")
    assert (failed.state, failed.rows, failed.error) == ("failed", 0, "page broke off")


def test_a_service_without_an_index_is_tried_again_then_told():
    pages = Pages({})
    pages.unlisted = {"A": 1, "C": 99}
    rows, careful = pull(pages, "A", "C")
    assert rows == ["A/p0", "A/p1", "A/p2"]
    assert states(careful) == {"A": "read", "C": "failed"}


def test_a_list_without_prices_is_told():
    rows, careful = pull(Pages({}), "Empty", "Nothing")
    assert rows == []
    assert states(careful) == {"Empty": "empty", "Nothing": "empty"}


def test_the_same_edition_is_not_read_again():
    pages = Pages({})
    pages.version = "20261228"
    _, first = pull(pages, "A")
    known = {part_key(o.service, o.region): o.version or "" for o in first.outcomes}
    pages.asked.clear()
    rows, careful = pull(pages, "A", known=known)
    assert (rows, pages.asked, states(careful)) == ([], [], {"A": "unchanged"})
    pages.version = "20261229"
    rows, careful = pull(pages, "A", known=known)
    assert len(rows) == 3
    assert states(careful) == {"A": "read"}


def test_a_connection_error_counts_as_a_failure():
    class Down(Pages):
        def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
            raise httpx.ConnectError("")

    _, careful = pull(Down({}), "A")
    assert [(o.state, o.error) for o in careful.outcomes] == [("failed", "ConnectError")]


def test_a_list_that_stopped_answering_is_left_alone_until_the_next_round():
    pages = Pages({(name, 0): 1 for name in "ABC"})
    rows, careful = pull(pages, *"ABCDE")
    assert [service for service, page in pages.asked if page == 0] == [*"ABC", *"ABC", *"DE"]
    assert len(rows) == 15
    assert set(states(careful).values()) == {"read"}


def test_what_the_provider_refuses_is_not_asked_for_again():
    class Refused(Pages):
        def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
            self.asked.append((service, 0))
            if service == "A":
                raise FetchError("answered HTTP 403", final=True)

            def read(_: str | None) -> Iterator[PriceRow]:
                self.asked.append((service, 1))
                yield row(service, "p")
                raise FetchError("answered HTTP 404", final=True)

            return [PricePart(service, None, read)]

    pages = Refused({})
    rows, careful = pull(pages, "A", "B")
    assert rows == []
    assert pages.asked == [("A", 0), ("B", 0), ("B", 1)]
    assert states(careful) == {"A": "failed", "B": "failed"}
