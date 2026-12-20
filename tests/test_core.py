import pytest

from pytest_query import Queries, Query, capture_queries, formatter
from pytest_query.capture import record, run
from pytest_query.query import Table, same_table


def test_same_table():
    assert same_table("users", "users")
    assert same_table("public.users", "users")
    assert same_table("users", "public.users")
    assert not same_table("public.users", "audit.users")
    assert not same_table("users", "user")


def test_table_names_match_ignoring_case_as_unquoted_sql_names_do():
    assert same_table("users", "USERS")
    assert same_table("Public.Users", "users")
    assert Query("SELECT * FROM USERS").touches("users")


def test_a_model_matches_only_its_databases():
    on_default = Query('SELECT * FROM "users"', database="default")
    on_replica = Query('SELECT * FROM "users"', database="replica")
    model = Table("users", frozenset({"default"}))
    assert on_default.touches(model)
    assert not on_replica.touches(model)
    assert on_replica.touches("users")  # a table name matches any database


def test_n_plus_ones_are_per_database_and_run():
    def q(database="default", run=None):
        return Query("SELECT * FROM posts WHERE user_id = 1", database=database, backtrace=("app.py:1 in f",), run=run)

    assert len(Queries([q(), q()]).n_plus_ones()) == 1
    assert Queries([q(), q("replica")]).n_plus_ones() == []
    assert Queries([q(run=1), q(run=2)]).n_plus_ones() == []
    assert Queries([q(run=1), q(run=1)]).n_plus_ones()[0][0].run == 1


def test_queries_with_no_call_site_are_not_an_n_plus_one():
    # e.g. from a thread running only library code: nothing says they share a call site
    query = Query("SELECT * FROM posts WHERE user_id = 1")
    assert Queries([query, query]).n_plus_ones() == []


def test_recursion_shares_a_call_stack():
    query = Query("SELECT 1", backtrace=("a.py:2 in walk", "a.py:2 in walk", "a.py:9 in main"))
    assert query.call_stack == ("a.py:2 in walk", "a.py:9 in main")


def test_listing_names_databases_when_there_are_several(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.several_databases", lambda: True)
    query = Query("SELECT * FROM audits", params=[1], database="replica")
    assert formatter.listing(Queries([query])) == "  - SELECT * FROM audits  [1]  (audits @replica)"


def test_a_nested_run_leaves_the_outer_one_running():
    # a request (outer) that runs a task eagerly (inner)
    with capture_queries() as queries:
        with run():
            record("SELECT * FROM users")
            with run():
                record("SELECT * FROM posts")
            record("SELECT * FROM users")
        record("SELECT * FROM users")
    request, task, rest_of_request, outside = queries
    assert rest_of_request.run == request.run is not None
    assert task.run not in (None, request.run)
    assert outside.run is None


def test_bytes_sql_is_decoded():
    with capture_queries() as queries:
        record(b"SELECT * FROM users")
    assert queries[0].sql == "SELECT * FROM users"
    assert queries[0].tables == ("users",)


@pytest.mark.parametrize(
    ("sql", "shown"),
    [
        ("SELECT a,\n       b \nFROM t", "SELECT a, b FROM t"),
        ("SELECT 'a\n  b',  \"x  y\" FROM t", "SELECT 'a\n  b', \"x  y\" FROM t"),
        ("SELECT $$a  b$$,  $q$ c  d $q$", "SELECT $$a  b$$, $q$ c  d $q$"),
        ("SELECT 1 -- a  note\n  FROM t", "SELECT 1 -- a  note\n FROM t"),  # the newline ends the comment
    ],
)
def test_listing_squishes_whitespace_outside_literals(sql, shown):
    assert formatter.line(Query(sql)).startswith(shown + "  (")


def test_listing_shows_psycopg_numbers_as_numbers():
    Int4 = type("Int4", (int,), {"__module__": "psycopg.types.numeric", "__repr__": lambda s: f"Int4({int(s)})"})
    Float8 = type("Float8", (float,), {"__module__": "psycopg.types.numeric"})
    query = Query("SELECT * FROM t WHERE a = %s AND b = %s", params=(Int4(10), Float8(1.5)))
    assert "  [10, 1.5]  " in formatter.line(query)


def test_known_tables_are_read_once_and_vouched_for_whole(monkeypatch):
    from pytest_query import backends

    monkeypatch.setattr(backends, "_known", None)  # restored after

    def found(django, sqlalchemy):
        monkeypatch.setattr(backends.django, "known_tables", lambda: django)
        monkeypatch.setattr(backends.sqlalchemy, "known_tables", lambda: sqlalchemy)

    found({"users"}, {"books"})
    assert backends.known_tables(fresh=True) == {"users", "books"}
    found(set(), {"posts"})
    assert backends.known_tables() == {"users", "books"}  # cached
    assert backends.known_tables(fresh=True) == {"posts"}
    found(None, {"posts"})
    assert backends.known_tables(fresh=True) is None  # a database couldn't be read
    found(set(), set())
    assert backends.known_tables(fresh=True) is None  # nothing known
