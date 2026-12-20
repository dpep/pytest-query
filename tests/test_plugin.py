import re

import pytest
from sqlalchemy import create_engine, text

from pytest_query import assert_no_queries, assert_queries, ignoring

pytest_plugins = ["pytester"]


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn


def test_ignoring_takes_a_str_or_regex_searched_in_the_sql(conn):
    with ignoring("health", re.compile(r"SELECT 2\b")), assert_no_queries():
        conn.execute(text("SELECT 1 /* healthcheck */"))
        conn.execute(text("SELECT 2"))
    with assert_queries(exactly=1):
        conn.execute(text("SELECT 1 /* healthcheck */"))


def test_ignoring_refuses_a_bad_pattern_at_once():
    with pytest.raises(TypeError, match="a str or compiled regex"):
        ignoring(5)
    with pytest.raises(re.error):
        ignoring("(")


def test_ini_ignores_for_the_run_and_the_marker_for_a_test(pytester):
    pytester.makeini("""
        [pytest]
        query_ignore =
            healthcheck
    """)
    pytester.makepyfile("""
        import pytest
        from sqlalchemy import create_engine, text
        from pytest_query import assert_no_queries, assert_queries

        def run(sql):
            with create_engine("sqlite://").connect() as conn:
                conn.execute(text(sql))

        @pytest.mark.query_ignore("SELECT 2")
        def test_marked():
            with assert_no_queries():
                run("SELECT 1 /* healthcheck */")
                run("SELECT 2")

        def test_unmarked():
            with assert_queries(exactly=1):
                run("SELECT 1 /* healthcheck */")
                run("SELECT 2")
    """)
    pytester.runpytest_subprocess("-p", "no:django").assert_outcomes(passed=2)
