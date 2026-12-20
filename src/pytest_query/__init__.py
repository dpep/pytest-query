"""Assertions on the SQL a block of code runs, for Django and SQLAlchemy:
which tables it touches, how often, and whether it has an N+1.

    from pytest_query import assert_queries, assert_only_queries, assert_writes, assert_no_n_plus_one

    with assert_queries(User, exactly=1):
        User.objects.first()

    with assert_only_queries("users", "orders", "payments"):
        checkout()

    with assert_writes({"orders": 2, "payments": 1}):
        checkout()

    with assert_no_n_plus_one():
        client.get("/users")
"""

from . import sql
from .assertions import (
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_no_queries,
    assert_no_writes,
    assert_only_queries,
    assert_queries,
    assert_writes,
)
from .capture import capture as capture_queries
from .capture import ignore, ignoring
from .queries import Queries
from .query import Query, Table

__version__ = "0.1.0"

__all__ = [
    "Queries",
    "Query",
    "Table",
    "assert_n_plus_one",
    "assert_no_n_plus_one",
    "assert_no_queries",
    "assert_no_writes",
    "assert_only_queries",
    "assert_queries",
    "assert_writes",
    "capture_queries",
    "ignore",
    "ignoring",
    "sql",
]
