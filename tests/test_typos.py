"""A str that can't be the table it means is refused: in a negative assertion
it would pass forever."""

import re

import pytest
from sqlalchemy import create_engine, text

from pytest_query import (
    Queries,
    Query,
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_no_queries,
    assert_no_writes,
    assert_queries,
)
from pytest_query.targets import near_miss

KNOWN = {"store_author", "store_book", "audit.events"}


@pytest.fixture(autouse=True)
def known(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda: KNOWN)


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn


@pytest.mark.parametrize(
    ("assertion", "guess"),
    [
        (lambda: assert_no_queries("store_authr"), "store_author"),
        (lambda: assert_queries({"store_bok": 0}), "store_book"),
        (lambda: assert_queries("author"), "store_author"),
        (lambda: assert_queries("evnts"), "events"),  # bare, as written: it matches the table in any schema
        (lambda: assert_no_n_plus_one("store_bok"), "store_book"),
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
        assert_no_n_plus_one(target)


@pytest.mark.parametrize("target", ["INSERT", "select", "Drop"])
def test_a_statement_keyword_is_refused(target):
    advice = (
        rf"{target!r} is a SQL keyword; to match SQL, use a compiled regex: re\.compile\(r'\\b{target.upper()}\\b'\)"
    )
    with pytest.raises(ValueError, match=advice), assert_no_queries(target):
        pass


def test_a_statement_keyword_that_names_a_models_table_is_allowed(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda: {"audit.update"})
    with assert_no_queries("update"):
        pass


@pytest.mark.parametrize("name", ['"store_books"', "`store_books`", "[store_books]"])
def test_the_regex_for_a_quoted_name_matches_the_table(name):
    with pytest.raises(ValueError, match="use a compiled regex") as refusal, assert_no_queries(name):
        pass
    regex = eval(str(refusal.value).rsplit("regex: ", 1)[1])
    assert regex.search(f"INSERT INTO {name} VALUES (1)")


def test_touching_refuses_what_the_assertions_refuse():
    queries = Queries([Query("SELECT * FROM store_author")])
    with pytest.raises(ValueError, match="did you mean 'store_author'"):
        queries.touching("store_authr")
    with pytest.raises(ValueError, match="can't be a table name"):
        queries.touching("FROM store_author")
    with pytest.raises(ValueError, match="is a SQL keyword"):
        queries.touching("SELECT")
    assert queries.touching("store_author") == queries
    with pytest.raises(TypeError, match=r"to match SQL, use matching\(re\.compile\('x'\)\)"):
        queries.touching(re.compile("x"))


@pytest.mark.parametrize(
    ("pattern", "sql", "found"),
    [
        ("for update", "SELECT 1 FROM a FOR UPDATE", "FOR UPDATE"),
        ("orders.status", 'SELECT "orders"."status" FROM "orders"', '"orders"."status"'),
        ('SET "status"', "UPDATE `orders` SET `status` = %s", "SET `status`"),
        ("ORDER  BY id", 'SELECT 1 FROM a ORDER BY "id"', 'ORDER BY "id"'),
        ("count(", "SELECT COUNT (*) FROM a", "COUNT ("),
        ("UPDTE", "UPDATE a SET b = 1", "UPDATE"),
        ("FOR UDPATE", "SELECT 1 FROM a FOR UPDATE", "FOR UPDATE"),
        ('COUTN("id")', 'SELECT COUNT("id") FROM a', 'COUNT("id")'),
    ],
)
def test_a_pattern_that_differs_only_in_case_quotes_spacing_or_a_keyword_typo(pattern, sql, found):
    assert near_miss(pattern, [sql]) == found


@pytest.mark.parametrize(
    ("pattern", "sql"),
    [
        ("INSERT", 'SELECT "inserted_at", "last_insert" FROM a'),  # only part of a word
        ("order by", "SELECT orderby FROM a"),
        ("users posts", "SELECT 1 FROM users, posts"),
        ('"', "SELECT 1 FROM a"),
        ("UPDATE", "SELECT CAST(a AS DATE) FROM b"),  # a real keyword, close to another
        ("FOR UPDTE", "UPDATE a SET b = 1"),  # the rest must match too
        ("post_id", "SELECT host_id FROM a"),  # names can be this close
        ("orders", "SELECT 1 FROM a ORDER BY b"),
    ],
)
def test_a_pattern_that_is_not_in_the_sql(pattern, sql):
    assert near_miss(pattern, [sql]) is None


def test_a_near_miss_is_refused_rather_than_passing(conn):
    message = r"'select 1' matches no query as written, but one has 'SELECT 1'\Z"
    for assertion in (
        assert_no_queries(matching="select 1"),
        assert_no_n_plus_one(matching="select 1"),
        assert_queries(matching="select 1"),
    ):
        with pytest.raises(ValueError, match=message), assertion:
            conn.execute(text("SELECT 1"))


def test_a_pattern_is_accepted_when_it_matches_or_nothing_is_close(conn):
    with assert_queries(matching="select 1", exactly=1), assert_no_queries(matching="FOR UPDATE"):
        conn.execute(text("select 1"))
        conn.execute(text("SELECT 1"))


def test_a_regex_is_taken_as_written(conn):
    with assert_no_queries(matching=re.compile("select 1")):
        conn.execute(text("SELECT 1"))


def test_a_near_miss_counts_only_where_the_assertion_looks(conn):
    with assert_no_writes(matching="select 1"):
        conn.execute(text("SELECT 1"))
