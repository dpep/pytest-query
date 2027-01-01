"""One captured query."""

from __future__ import annotations

import functools
import threading
from dataclasses import dataclass, field
from typing import Any

from . import sql as SQL
from .errors import hide_own_errors
from .targets import Column, Table, same_table

__all__ = ["Query"]

__tracebackhide__ = hide_own_errors


@dataclass(frozen=True, eq=False)
class Query:
    """One captured query. Patterns match ``sql_without_comments``, so
    query-log tags (sqlcommenter) can't satisfy them.

    Compared by identity: two runs of the same SQL are two queries."""

    sql: str
    params: Any = None
    database: str | None = None
    stack: tuple[str, ...] = ()  # the lines of your code that ran it, nearest first
    thread: int = field(default_factory=threading.get_ident)
    _many: bool = False  # an executemany: params is its rows
    _run: int | None = None  # the request or task it ran in, as an id; None outside one
    # the nearest frame outside the ORM: tells apart library lines that query under one line of yours
    _issuer: tuple[str, int, str] | None = None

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
    def call_site(self) -> str | None:
        """The nearest line of your code that ran it."""
        return self.stack[0] if self.stack else None

    @property
    def _call_stack(self) -> tuple[str, ...]:
        """The stack with re-entered lines dropped, so each level of a
        recursion shares one call stack."""
        return tuple(dict.fromkeys(self.stack))

    def _touches(self, table: Table, *, writes: bool = False) -> bool:
        """writes: only the tables the query writes, not ones it reads in a
        subquery or join."""
        names = self.write_tables if writes else self.tables
        return table.matches_database(self.database) and any(same_table(table.name, n) for n in names)

    @functools.cached_property
    def _columns(self) -> list[tuple[str, str]]:
        return SQL.columns(self.sql)

    def _names(self, column: Column) -> bool:
        """Whether it names the column, or selects every column of its table."""
        return column.table.matches_database(self.database) and any(
            name.lower() in (column.name.lower(), "*") and same_table(column.table.name, table)
            for table, name in self._columns
        )

    def __repr__(self) -> str:
        return f"<Query {self.sql!r}>"
