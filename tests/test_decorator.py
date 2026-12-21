"""The assertions as decorators: every kind of function runs its body inside
the block."""

import asyncio
import inspect

import pytest
from sqlalchemy import create_engine, text

import pytest_query
from pytest_query import assert_no_queries, assert_queries

pytest_plugins = ["pytester"]

FAILED = "expected block not to query the database"


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn


def test_a_generator_function_queries_inside_the_block(conn):
    @assert_no_queries()
    def rows():
        yield conn.execute(text("SELECT 1")).scalar()

    assert inspect.isgeneratorfunction(rows)  # pytest runs a yield fixture by this
    with pytest.raises(AssertionError, match=FAILED):
        list(rows())


def test_a_generator_keeps_send_and_return(conn):
    @assert_queries(exactly=1)
    def echo():
        received = yield conn.execute(text("SELECT 1")).scalar()
        return received

    gen = echo()
    assert next(gen) == 1
    with pytest.raises(StopIteration) as stop:
        gen.send("hi")
    assert stop.value.value == "hi"


def test_an_async_generator_function_queries_inside_the_block(conn):
    @assert_no_queries()
    async def rows():
        yield conn.execute(text("SELECT 1")).scalar()

    async def consume():
        return [row async for row in rows()]

    assert inspect.isasyncgenfunction(rows)
    with pytest.raises(AssertionError, match=FAILED):
        asyncio.run(consume())


def test_decorates_a_classmethod_or_staticmethod(conn):
    class Repo:
        @assert_no_queries()
        @classmethod
        def by_class(cls):
            conn.execute(text("SELECT 1"))

        @assert_no_queries()
        @staticmethod
        def static():
            conn.execute(text("SELECT 1"))

    for method in (Repo.by_class, Repo().by_class, Repo.static, Repo().static):
        with pytest.raises(AssertionError, match=FAILED):
            method()


def test_a_decorator_without_parentheses_is_refused():
    def func():
        pass

    for assertion in (pytest_query.assert_no_writes, pytest_query.assert_no_n_plus_one, pytest_query.assert_queries):
        message = rf"{assertion.__name__} decorates a function with parentheses: @{assertion.__name__}\(\)"
        for bare in (func, staticmethod(func)):
            with pytest.raises(TypeError, match=message):
                assertion(bare)


def test_a_class_is_refused():
    # wrapped in a function, a test class would never be collected
    with pytest.raises(TypeError, match="decorate its methods instead of the class TestThings"):
        assert_no_queries()(type("TestThings", (), {}))


TRACEBACK_TEST = """
import pytest
from sqlalchemy import create_engine, text
from pytest_query import assert_no_queries, assert_queries, capture_queries, ignore_queries

def query():
    with create_engine("sqlite://").connect() as conn:
        conn.execute(text("SELECT 1"))

def test_block():
    with assert_no_queries():
        query()

@assert_no_queries()
def test_decorated():
    query()

def test_refused():
    assert_queries(at_least=-1)

def test_a_bad_pattern_to_ignore():
    ignore_queries(5)

def test_no_orm(monkeypatch):
    monkeypatch.setattr("pytest_query.capture._installed", False)
    monkeypatch.setattr("pytest_query.backends.install", lambda: False)
    with capture_queries():
        pass

@pytest.mark.ignore_queries(5)
def test_a_bad_marker():
    pass
"""


def test_tracebacks_end_at_the_callers_line(pytester):
    pytester.makepyfile(TRACEBACK_TEST)
    result = pytester.runpytest("-p", "no:cacheprovider", "-p", "no:django")
    result.assert_outcomes(failed=5, errors=1)
    shown = result.stdout.str()
    assert "pytest_query/" not in shown
    assert "contextlib" not in shown  # a decorator's wrapper is ours on every Python
