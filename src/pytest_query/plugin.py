"""pytest plugin: a change to ``pytest_query.ignore`` made inside a test lasts
for that test. Changes made at import time (in conftest.py) last for the
session."""

import pytest

from . import capture


@pytest.fixture(autouse=True)
def _pytest_query_ignore_scope():
    saved = list(capture.ignore)
    yield
    capture.ignore[:] = saved
