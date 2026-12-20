"""pytest plugin: queries to ignore, for the run (the ``query_ignore`` ini
option) or for one test (the ``query_ignore`` marker)."""

import pytest

from . import capture


def pytest_addoption(parser):
    parser.addini("query_ignore", type="linelist", default=[], help="regexes of queries pytest-query doesn't count")


def pytest_configure(config):
    config.addinivalue_line("markers", "query_ignore(*patterns): don't count queries matching these regexes")
    capture.ignore_always(config.getini("query_ignore"))
    capture.install()


@pytest.fixture(autouse=True)
def _pytest_query_ignore(request):
    patterns = [p for marker in request.node.iter_markers("query_ignore") for p in marker.args]
    with capture.ignoring(*patterns):
        yield
