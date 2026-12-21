"""One assertion or capture object holds one open block at a time."""

import asyncio
import re
import threading

import pytest
from sqlalchemy import create_engine, text

from pytest_query import assert_no_queries, assert_queries, capture, capture_queries


@pytest.fixture
def conn():
    with create_engine("sqlite://").connect() as conn:
        yield conn
    assert capture._active == []


def already_open(name):
    return pytest.raises(
        RuntimeError, match=re.escape(f"this {name}() is already open; call it again for a nested block")
    )


def test_a_capture_opened_twice_is_refused_and_keeps_counting(conn):
    shared = capture_queries()
    with shared as queries:
        conn.execute(text("SELECT 1"))
        with already_open("capture_queries"), shared:
            pass
        conn.execute(text("SELECT 2"))
    assert len(queries) == 2


def test_an_assertion_opened_twice_is_refused_and_still_checks(conn):
    shared = assert_no_queries()
    with pytest.raises(AssertionError, match="it made 1 query"), shared:
        with already_open("assert_no_queries"), shared:
            pass
        conn.execute(text("SELECT 1"))


def test_a_refused_block_leaves_the_outer_ones_exception(conn):
    shared = assert_no_queries()
    with pytest.raises(KeyError, match="the real error"), shared:
        with already_open("assert_no_queries"), shared:
            pass
        raise KeyError("the real error")


def test_overlapping_tasks_cannot_share_one(conn):
    shared = assert_queries(exactly=1)

    async def task(delay):
        with shared:
            conn.execute(text("SELECT 1"))
            await asyncio.sleep(delay)

    async def overlap():
        return await asyncio.gather(task(0.02), task(0.01), return_exceptions=True)

    first, second = asyncio.run(overlap())
    assert first is None
    with already_open("assert_queries"):
        raise second


def test_threads_cannot_share_one_at_once(conn):
    shared = assert_queries()
    refused = []

    def work():
        try:
            with shared:
                pass
        except RuntimeError as error:
            refused.append(error)

    with shared:
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        conn.execute(text("SELECT 1"))
    assert len(refused) == 1


def test_a_block_is_checked_apart_from_the_next_one(conn, monkeypatch):
    shared = assert_no_queries()
    close = capture_queries.__exit__

    def close_then_reopen(self, *exc):
        close(self, *exc)
        monkeypatch.undo()
        shared.__enter__()  # as another thread may, before the check

    monkeypatch.setattr(capture_queries, "__exit__", close_then_reopen)
    try:
        with pytest.raises(AssertionError, match="it made 1 query"), shared:
            conn.execute(text("SELECT 1"))
    finally:
        shared.__exit__(None, None, None)


def test_one_object_is_reused_in_turn_and_decorates_while_open(conn):
    shared = assert_queries(exactly=1)

    @shared
    def query():
        conn.execute(text("SELECT 1"))

    for _ in range(2):
        with shared:
            query()
