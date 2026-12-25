import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="Rewrite golden files from the current output; review the diff before committing.",
    )
    parser.addoption(
        "--agreement",
        action="store_true",
        default=False,
        help="Also run the long comparisons of the load model with the request simulator.",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--agreement"):
        return
    skip = pytest.mark.skip(reason="long comparison; run with --agreement")
    for item in items:
        if item.get_closest_marker("agreement") is not None:
            item.add_marker(skip)
