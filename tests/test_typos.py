"""A table name close to a model's table, but not one, is refused as a typo:
in a negative assertion it would pass forever."""

import re

import pytest

from pytest_query import assert_n_plus_one, assert_no_n_plus_one, assert_no_queries, assert_queries

KNOWN = {"store_author", "store_book", "audit.events"}


@pytest.fixture(autouse=True)
def known(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda: KNOWN)


@pytest.mark.parametrize(
    ("assertion", "guess"),
    [
        (lambda: assert_no_queries("store_authr"), "store_author"),
        (lambda: assert_queries({"store_bok": 0}), "store_book"),
        (lambda: assert_queries("author"), "store_author"),
        (lambda: assert_queries("evnts"), "events"),  # bare, as written: it matches the table in any schema
        (lambda: assert_no_n_plus_one(on="store_bok"), "store_book"),
        (lambda: assert_n_plus_one(exclude=["store_book", "store_authr"]), "store_author"),
    ],
)
def test_a_near_miss_is_refused_with_a_guess(assertion, guess):
    with pytest.raises(ValueError, match=rf"names no model's table; did you mean '{guess}'\?"), assertion():
        pass


@pytest.mark.parametrize(
    "target",
    [
        "store_author",
        "STORE_AUTHOR",  # unquoted SQL names ignore case
        "events",  # known in a schema
        "public.store_book",
        "audit.evnts",  # schema-qualified: not refused
        "pg_class",  # unknown, and close to nothing known
        re.compile("store_authr"),  # a pattern isn't a table name
    ],
)
def test_a_known_or_unrelated_name_is_allowed(target):
    with assert_no_queries(target):
        pass


@pytest.mark.parametrize("target", ["COUNT(*)", "FROM users", "users\n", "*"])
def test_sql_given_as_a_table_name_is_refused(target):
    with pytest.raises(ValueError, match=r"can't be a table name; to match SQL, use a compiled regex: re\.compile"):
        assert_no_queries(target)
    with pytest.raises(ValueError, match="can't be a table name"):
        assert_no_n_plus_one(on=[target])


def test_a_bare_keyword_is_left_alone():
    with assert_no_queries("SELECT"):  # a table could be named that
        pass
