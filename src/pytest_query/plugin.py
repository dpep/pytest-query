"""pytest plugin: queries to ignore, for the run (the ``ignore_queries`` ini
option) or for one test (the ``ignore_queries`` marker), and how much a failure
lists."""

import pytest

from . import capture, formatter
from .errors import hide_own_errors

__tracebackhide__ = hide_own_errors


def pytest_addoption(parser):
    parser.addini("ignore_queries", type="linelist", default=[], help="text in the SQL of queries not to count")


def pytest_configure(config):
    formatter.verbosity = config.get_verbosity()
    config.addinivalue_line(
        "markers", "ignore_queries(*patterns): don't count queries containing a str or matching a regex"
    )
    try:
        capture.ignore_for_run(config.getini("ignore_queries"))
    except ValueError as error:
        raise pytest.UsageError(f"ignore_queries option: {error}") from None


@pytest.fixture(autouse=True)
def _pytest_query_ignore(request):
    patterns = [p for marker in request.node.iter_markers("ignore_queries") for p in marker.args]
    try:
        ignored = capture.ignore_queries(*patterns)
    except (TypeError, ValueError) as error:
        raise type(error)(f"ignore_queries marker: {error}") from None
    with ignored:
        yield
