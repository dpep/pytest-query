from pytest_query import Queries, Query, Table, formatter
from pytest_query.query import same_table


def test_same_table():
    assert same_table("users", "users")
    assert same_table("public.users", "users")
    assert same_table("users", "public.users")
    assert not same_table("public.users", "audit.users")
    assert not same_table("users", "user")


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


def test_recursion_shares_a_call_stack():
    query = Query("SELECT 1", backtrace=("a.py:2 in walk", "a.py:2 in walk", "a.py:9 in main"))
    assert query.call_stack == ("a.py:2 in walk", "a.py:9 in main")


def test_listing_names_databases_when_there_are_several(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.django.several_databases", lambda: True)
    query = Query("SELECT * FROM audits", params=[1], database="replica")
    assert formatter.listing(Queries([query])) == "  - SELECT * FROM audits  [1]  (audits @replica)"
