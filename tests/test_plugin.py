import asyncio
import re

import pytest
from sqlalchemy import create_engine, text

from pytest_query import assert_no_queries, assert_queries, ignore_queries

pytest_plugins = ["pytester"]


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn


def test_ignore_queries_takes_a_str_as_a_substring_and_a_compiled_regex_as_a_regex(conn):
    with ignore_queries("[healthcheck]", re.compile(r"SELECT 2\b")), assert_no_queries():
        conn.execute(text("SELECT 1 /* [healthcheck] */"))
        conn.execute(text("SELECT 2"))
    with ignore_queries("[healthcheck]"), assert_queries(exactly=1):
        conn.execute(text("SELECT 1 /* healthcheck */"))


def test_ignore_queries_refuses_a_bad_pattern_at_once():
    with pytest.raises(TypeError, match="a str or compiled regex"):
        ignore_queries(5)


def test_ignore_queries_decorates_every_kind_of_function(conn):
    select = text("SELECT 1 /* noise */")
    ignored = ignore_queries("noise")

    @ignored
    def function():
        conn.execute(select)

    @ignored
    def generator():
        yield conn.execute(select)

    @ignored
    async def coroutine():
        conn.execute(select)

    @ignored
    async def async_generator():
        yield conn.execute(select)

    async def consume():
        await coroutine()
        return [row async for row in async_generator()]

    with assert_no_queries():
        function()
        list(generator())
        asyncio.run(consume())
    with assert_queries(exactly=1):
        conn.execute(select)  # and nothing is ignored afterwards


def test_ignore_queries_blocks_can_overlap(conn):
    # as decorated coroutines do, when a loop interleaves them
    first, second = ignore_queries("one"), ignore_queries("two")
    first.__enter__()
    second.__enter__()
    first.__exit__(None, None, None)
    with assert_queries(matching="one", exactly=1), assert_no_queries(matching="two"):
        conn.execute(text("SELECT 1 AS one"))
        conn.execute(text("SELECT 1 AS two"))
    second.__exit__(None, None, None)
    with assert_queries(exactly=2):
        conn.execute(text("SELECT 1 AS one"))
        conn.execute(text("SELECT 1 AS two"))


def test_vv_lists_the_queries_that_are_not_at_fault(pytester):
    pytester.makepyfile("""
        from pytest_query import assert_no_queries
        from sqlalchemy import create_engine, text

        def test_noisy():
            with create_engine("sqlite://").connect() as conn, assert_no_queries(matching="2"):
                conn.execute(text("SELECT 1"))
                conn.execute(text("SELECT 2"))
    """)
    short = pytester.runpytest_subprocess("-p", "no:django")
    short.stdout.fnmatch_lines(["E * [*] SELECT 2*", "E * ... and 1 other query (add -vv to list it)"])
    short.stdout.no_fnmatch_line("E * - SELECT 1*")
    full = pytester.runpytest_subprocess("-p", "no:django", "-vv")
    full.stdout.fnmatch_lines(["E * - SELECT 1*", "E * [*] SELECT 2*"])


def test_a_bad_marker_pattern_names_the_marker(pytester):
    pytester.makepyfile("""
        import pytest

        @pytest.mark.ignore_queries(5)
        def test_marked():
            pass
    """)
    result = pytester.runpytest_subprocess("-p", "no:django")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*ignore_queries marker*a str or compiled regex*got 5*"])


@pytest.mark.parametrize("empty", ["", " ", re.compile("")])
def test_an_empty_pattern_is_refused(empty):
    for refused in (lambda: ignore_queries(empty), lambda: assert_queries(matching=empty)):
        with pytest.raises(ValueError, match="an empty pattern matches every query"):
            refused()


def test_an_empty_marker_or_ini_pattern_is_refused(pytester):
    pytester.makepyfile("""
        import pytest

        @pytest.mark.ignore_queries("")
        def test_marked():
            pass
    """)
    result = pytester.runpytest_subprocess("-p", "no:django")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*ignore_queries marker: an empty pattern matches every query*"])

    pytester.makepyprojecttoml("""
        [tool.pytest.ini_options]
        ignore_queries = [""]
    """)
    result = pytester.runpytest_subprocess("-p", "no:django")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["ERROR: ignore_queries option: an empty pattern matches every query"])


def test_ini_ignores_for_the_run_and_the_marker_for_a_test(pytester):
    pytester.makeini("""
        [pytest]
        ignore_queries =
            [healthcheck]
    """)
    pytester.makepyfile("""
        import pytest
        from sqlalchemy import create_engine, text
        from pytest_query import assert_no_queries, assert_queries

        def run(sql):
            with create_engine("sqlite://").connect() as conn:
                conn.execute(text(sql))

        @pytest.mark.ignore_queries("select 2")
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
