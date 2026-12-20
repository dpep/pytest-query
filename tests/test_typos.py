"""A table name close to a known table, but not one, is refused as a typo:
in a negative assertion it would pass forever."""

import re

import pytest

from pytest_query import assert_n_plus_one, assert_no_n_plus_one, assert_no_queries, assert_queries

KNOWN = {"store_author", "store_book", "audit.events"}


@pytest.fixture(autouse=True)
def known(monkeypatch):
    tables = {False: KNOWN, True: KNOWN}  # fresh => tables
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda *, fresh=False: tables[fresh], raising=False)
    return tables


@pytest.mark.parametrize(
    ("assertion", "guess"),
    [
        (lambda: assert_no_queries("store_authr"), "store_author"),
        (lambda: assert_queries({"store_bok": 0}), "store_book"),
        (lambda: assert_queries("STORE_AUTHOR", exactly=1), "store_author"),
        (lambda: assert_queries("author"), "store_author"),
        (lambda: assert_no_n_plus_one(on="store_bok"), "store_book"),
        (lambda: assert_n_plus_one(exclude=["store_book", "store_authr"]), "store_author"),
    ],
)
def test_a_near_miss_is_refused_with_a_guess(assertion, guess):
    with pytest.raises(ValueError, match=rf"names no known table; did you mean '{guess}'\?"), assertion():
        pass


@pytest.mark.parametrize(
    "target",
    [
        "store_author",
        "events",  # known in a schema
        "public.store_book",
        "pg_class",  # unknown, and close to nothing known
        re.compile("store_authr"),  # a pattern isn't a table name
    ],
)
def test_a_known_or_unrelated_name_is_allowed(target):
    with assert_no_queries(target):
        pass


def test_a_table_created_since_the_last_look_is_allowed(known):
    known[True] = KNOWN | {"store_authors"}
    with assert_no_queries("store_authors"):
        pass


def test_no_check_when_the_tables_are_unknown(known):
    known[False] = known[True] = None
    with assert_no_queries("store_authr"):
        pass
