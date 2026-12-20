import re

import pytest
from sqlalchemy import create_engine, text

from pytest_query import assert_no_queries, assert_queries, ignoring

pytest_plugins = ["pytester"]


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn


def test_ignoring_takes_a_str_as_a_substring_and_a_compiled_regex_as_a_regex(conn):
    with ignoring("[healthcheck]", re.compile(r"SELECT 2\b")), assert_no_queries():
        conn.execute(text("SELECT 1 /* [healthcheck] */"))
        conn.execute(text("SELECT 2"))
    with ignoring("[healthcheck]"), assert_queries(exactly=1):
        conn.execute(text("SELECT 1 /* healthcheck */"))


def test_ignoring_refuses_a_bad_pattern_at_once():
    with pytest.raises(TypeError, match="a str or compiled regex"):
        ignoring(5)


def test_a_bad_marker_pattern_names_the_marker(pytester):
    pytester.makepyfile("""
        import pytest

        @pytest.mark.query_ignore(5)
        def test_marked():
            pass
    """)
    result = pytester.runpytest_subprocess("-p", "no:django")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*query_ignore marker*a str or compiled regex*got 5*"])


def test_ini_ignores_for_the_run_and_the_marker_for_a_test(pytester):
    pytester.makeini("""
        [pytest]
        query_ignore =
            [healthcheck]
    """)
    pytester.makepyfile("""
        import pytest
        from sqlalchemy import create_engine, text
        from pytest_query import assert_no_queries, assert_queries

        def run(sql):
            with create_engine("sqlite://").connect() as conn:
                conn.execute(text(sql))

        @pytest.mark.query_ignore("select 2")
        def test_marked():
            with assert_no_queries():
                run("SELECT 1 /* [healthcheck] */")
                run("select 2")

        def test_unmarked():
            with assert_queries(exactly=1):
                run("SELECT 1 /* [healthcheck] */")
                run("select 2")
    """)
    pytester.runpytest_subprocess("-p", "no:django").assert_outcomes(passed=2)
