import pytest

from pytest_query import Queries, Query, capture_queries, formatter
from pytest_query.capture import record, run
from pytest_query.targets import Table, same_table


def test_same_table():
    assert same_table("users", "users")
    assert same_table("public.users", "users")
    assert same_table("users", "public.users")
    assert not same_table("public.users", "audit.users")
    assert not same_table("users", "user")


def test_table_names_match_ignoring_case_as_unquoted_sql_names_do():
    assert same_table("users", "USERS")
    assert same_table("Public.Users", "users")
    assert len(Queries([Query("SELECT * FROM USERS")]).touching("users")) == 1


def test_a_model_matches_only_its_databases():
    on_default = Query('SELECT * FROM "users"', database="default")
    on_replica = Query('SELECT * FROM "users"', database="replica")
    model = Table("users", frozenset({"default"}))
    queries = Queries([on_default, on_replica])
    assert queries.touching(model) == [on_default]
    assert queries.touching("users") == queries  # a table name matches any database


def test_n_plus_ones_are_per_database_and_run():
    def q(database="default", run=None):
        return Query("SELECT * FROM posts WHERE user_id = 1", database=database, stack=("app.py:1 in f",), _run=run)

    assert len(Queries([q(), q()]).n_plus_ones) == 1
    assert Queries([q(), q("replica")]).n_plus_ones == []
    assert Queries([q(run=1), q(run=2)]).n_plus_ones == []
    assert Queries([q(run=1), q(run=1)]).n_plus_ones[0][0]._run == 1


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (Table("users"), Table("USERS")),
        (Table("users"), Table("public.users")),
        (Table("users", frozenset({"default", "replica"})), Table("users", frozenset({"default"}))),
    ],
)
def test_targets_that_one_query_could_match_overlap(a, b):
    assert a.overlaps(b)
    assert b.overlaps(a)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (Table("public.users"), Table("audit.users")),
        (Table("users", frozenset({"replica"})), Table("users", frozenset({"default"}))),
    ],
)
def test_targets_that_no_query_matches_both_of_do_not_overlap(a, b):
    assert not a.overlaps(b)


def test_fingerprints_keep_order_and_repeats():
    queries = Queries([Query(f"SELECT * FROM {table} WHERE id = 1") for table in ("b", "a", "b")])
    a, b = "SELECT * FROM a WHERE id = ?", "SELECT * FROM b WHERE id = ?"
    assert queries.fingerprints == [b, a, b]


def test_queries_with_no_call_site_of_yours_can_be_an_n_plus_one():
    # e.g. a generic ListView's template, on a live server's thread
    query = Query("SELECT * FROM posts WHERE user_id = 1")
    assert len(Queries([query, query]).n_plus_ones) == 1


def test_n_plus_ones_after_writes_are_the_repeated_writes():
    read = Query("SELECT * FROM posts WHERE id = 1")
    write = Query("UPDATE posts SET title = (SELECT name FROM users WHERE id = 1)")
    queries = Queries([read, read, write, write])
    assert queries.n_plus_ones == [[read, read]]
    assert queries.writes.n_plus_ones == [[write, write]]
    assert queries.writes.n_plus_ones[0].tables == ["posts"]


def test_each_level_of_a_recursion_shares_a_call_stack():
    main, walk = "a.py:9 in main", "a.py:2 in walk"
    levels = [Query("SELECT * FROM posts WHERE id = 1", stack=(*[walk] * depth, main)) for depth in (1, 2)]
    assert len(Queries(levels).n_plus_ones) == 1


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
    assert rest_of_request._run == request._run is not None
    assert task._run not in (None, request._run)
    assert outside._run is None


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
        ("SELECT /* don't */ id\n  FROM t WHERE a = 'x  y'", "SELECT /* don't */ id FROM t WHERE a = 'x  y'"),
    ],
)
def test_listing_squishes_whitespace_outside_literals(sql, shown):
    assert formatter.line(Query(sql)).startswith(shown + "  (")


def test_listing_shows_psycopg_numbers_as_numbers():
    Int4 = type("Int4", (int,), {"__module__": "psycopg.types.numeric", "__repr__": lambda s: f"Int4({int(s)})"})
    Float8 = type("Float8", (float,), {"__module__": "psycopg.types.numeric"})
    query = Query("SELECT * FROM t WHERE a = %s AND b = %s", params=(Int4(10), Float8(1.5)))
    assert "  [10, 1.5]  " in formatter.line(query)
