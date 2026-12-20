"""One captured query, and the table targets queries are matched against."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeAlias

from . import sql as SQL

if TYPE_CHECKING:
    from sqlalchemy import FromClause

__all__ = ["Pattern", "Query", "Table", "TableTarget", "Target", "same_table", "table"]

#: A pattern over the SQL: a compiled regex is searched, a str is a substring.
Pattern: TypeAlias = "str | re.Pattern[str]"
#: A table name, a Django or SQLAlchemy model, or a SQLAlchemy Table
#: (typed as FromClause, as ``Model.__table__`` is).
TableTarget: TypeAlias = "str | type | FromClause | Table"
#: A table target, or a compiled regex searched in the SQL.
Target: TypeAlias = "TableTarget | re.Pattern[str]"


def hide_own_errors(excinfo) -> bool:
    """For pytest's ``__tracebackhide__``: drop a module's frames from the
    failures and refusals it raises, so the traceback ends at the caller's
    line. --full-trace still shows them."""
    return excinfo is not None and excinfo.errisinstance((AssertionError, ValueError, TypeError))


__tracebackhide__ = hide_own_errors


@dataclass(frozen=True)
class Table:
    """What a table target matches: a table name and, for a Django model, the
    databases the router sends it to. None databases: any database."""

    name: str
    databases: frozenset[str] | None = None

    def __repr__(self) -> str:
        return repr(self.name)

    def __str__(self) -> str:
        return self.name

    def matches_database(self, database: str | None) -> bool:
        """A query with no recorded database could be on any."""
        return self.databases is None or database is None or database in self.databases

    def overlaps(self, other: object) -> bool:
        """Whether one query could match both."""
        return (
            isinstance(other, Table)
            and self.name == other.name
            and (self.databases is None or other.databases is None or self.databases == other.databases)
        )


@dataclass(frozen=True, eq=False)
class Query:
    """One captured query. Patterns match ``sql_without_comments``, so
    query-log tags (sqlcommenter) can't satisfy them.

    Compared by identity: two runs of the same SQL are two queries."""

    sql: str
    params: Any = None
    many: bool = False
    database: str | None = None
    backtrace: tuple[str, ...] = ()
    thread: int = field(default_factory=threading.get_ident)
    run: int | None = None  # the request or task it ran in, as an id; None outside one

    sql_without_comments: str = field(init=False)
    operation: str = field(init=False)
    tables: tuple[str, ...] = field(init=False)
    write_tables: tuple[str, ...] = field(init=False)
    fingerprint: str = field(init=False)

    def __post_init__(self) -> None:
        set_ = object.__setattr__
        set_(self, "sql_without_comments", SQL.strip_comments(self.sql))
        set_(self, "operation", SQL.operation(self.sql))
        set_(self, "tables", tuple(SQL.tables(self.sql)))
        set_(self, "write_tables", tuple(SQL.write_tables(self.sql)))
        set_(self, "fingerprint", SQL.fingerprint(self.sql))

    @property
    def is_write(self) -> bool:
        """Any statement that writes a table, so a writable CTE in a SELECT is
        one; ``operation`` stays the leading statement, for display."""
        return bool(self.write_tables)

    @property
    def is_read(self) -> bool:
        return self.operation == "select" and not self.is_write

    @property
    def source(self) -> str | None:
        """The nearest line of your code that ran it."""
        return self.backtrace[0] if self.backtrace else None

    @property
    def call_stack(self) -> tuple[str, ...]:
        """The backtrace with re-entered lines dropped, so each level of a
        recursion shares one call stack."""
        return tuple(dict.fromkeys(self.backtrace))

    def touches(self, target: TableTarget, *, writes: bool = False) -> bool:
        """A table name, model or Table. writes: only the tables the query
        writes, not ones it reads in a subquery or join."""
        t = table(target)
        names = self.write_tables if writes else self.tables
        return t.matches_database(self.database) and any(same_table(t.name, n) for n in names)

    def __repr__(self) -> str:
        return f"<Query {self.sql!r}>"


def same_table(a: str, b: str) -> bool:
    """Equal, or one side schema-qualified and its last segment the other's
    bare name. Two different schemas never match. Case is ignored, as SQL
    does for unquoted names."""
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    if ("." in a) == ("." in b):
        return False
    qualified, bare = (a, b) if "." in a else (b, a)
    return qualified.split(".")[-1] == bare


def table(target: TableTarget) -> Table:
    """A Table, from a table name, a Django model, a SQLAlchemy model or
    Table, or a Table."""
    if isinstance(target, Table):
        return target
    if isinstance(target, str):
        if target:
            return Table(target)
    else:
        # deferred: the backends import capture, which imports this module
        from .backends import model_table

        resolved = model_table(target)
        if resolved:
            return resolved
    raise TypeError(f"expected a table name or model, got {target!r}")


def is_pattern(target) -> bool:
    return isinstance(target, re.Pattern)
