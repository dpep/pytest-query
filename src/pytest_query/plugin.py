"""pytest plugin: queries to ignore, for the run (the ``query_ignore`` ini
option) or for one test (the ``query_ignore`` marker)."""

import pytest

from . import capture


def pytest_addoption(parser):
    parser.addini("query_ignore", type="linelist", default=[], help="text in the SQL of queries not to count")


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "query_ignore(*patterns): don't count queries containing a str or matching a regex"
    )
    capture.ignore_always(config.getini("query_ignore"))


@pytest.fixture(autouse=True)
def _pytest_query_ignore(request):
    patterns = [p for marker in request.node.iter_markers("query_ignore") for p in marker.args]
    try:
        ignoring = capture.ignoring(*patterns)
    except TypeError as error:
        raise TypeError(f"query_ignore marker: {error}") from None
    with ignoring:
        yield
