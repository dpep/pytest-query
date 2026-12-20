"""One captured query, and the table targets queries are matched against."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from . import sql as SQL

__all__ = ["Query", "Table", "same_table", "table"]


@dataclass(frozen=True)
class Table:
    """What a table target matches: a table name and, for a Django model, the
    databases the router sends it to. None databases: any database."""

    name: str
    databases: frozenset | None = None

    def __repr__(self):
        return repr(self.name)

    def __str__(self):
        return self.name

    def matches_database(self, database) -> bool:
        """A query with no recorded database could be on any."""
        return self.databases is None or database is None or database in self.databases

    def overlaps(self, other) -> bool:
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
    params: object = None
    many: bool = False
    database: str | None = None
    backtrace: tuple = ()
    thread: int = field(default_factory=threading.get_ident)
    run: int | None = None  # the request or task it ran in, as an id; None outside one

    sql_without_comments: str = field(init=False)
    operation: str = field(init=False)
    tables: tuple = field(init=False)
    write_tables: tuple = field(init=False)
    fingerprint: str = field(init=False)

    def __post_init__(self):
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
    def source(self):
        """The nearest line of your code that ran it."""
        return self.backtrace[0] if self.backtrace else None

    @property
    def call_stack(self) -> tuple:
        """The backtrace with re-entered lines dropped, so each level of a
        recursion shares one call stack."""
        return tuple(dict.fromkeys(self.backtrace))

    def touches(self, target, writes: bool = False) -> bool:
        """A table name, model or Table. writes: only the tables the query
        writes, not ones it reads in a subquery or join."""
        t = table(target)
        names = self.write_tables if writes else self.tables
        return t.matches_database(self.database) and any(same_table(t.name, n) for n in names)

    def __repr__(self):
        return f"<Query {self.sql!r}>"


def same_table(a: str, b: str) -> bool:
    """Equal, or one side schema-qualified and its last segment the other's
    bare name. Two different schemas never match."""
    if a == b:
        return True
    if ("." in a) == ("." in b):
        return False
    qualified, bare = (a, b) if "." in a else (b, a)
    return qualified.split(".")[-1] == bare


def table(target) -> Table:
    """A Table, from a table name, a Django model, a SQLAlchemy model or
    Table, or a Table."""
    if isinstance(target, Table):
        return target
    if isinstance(target, str):
        if target:
            return Table(target)
    else:
        resolved = _django_model(target) or _sqlalchemy_target(target)
        if resolved:
            return resolved
    raise TypeError(f"expected a table name or model, got {target!r}")


def is_pattern(target) -> bool:
    return isinstance(target, re.Pattern)


def _django_model(target):
    try:
        from django.db import models, router
    except ImportError:
        return None
    if not (isinstance(target, type) and issubclass(target, models.Model)):
        return None

    meta = target._meta
    name = target.__name__
    if meta.abstract:
        raise ValueError(f"{name} is abstract and has no table; target a concrete model, or a table name")
    if meta.proxy:
        # a proxy model's queries are its concrete model's
        concrete = meta.concrete_model
        raise ValueError(
            f"{name} is a proxy for {concrete.__name__} and shares its {meta.db_table!r} table, so its queries "
            f"can't be told apart; target {concrete.__name__} or {meta.db_table!r} instead"
        )

    databases = set()
    for route in (router.db_for_read, router.db_for_write):
        try:
            databases.add(route(target))
        except Exception:  # noqa: BLE001, S110 - a user's router may need hints we can't give; any database then
            pass
    return Table(meta.db_table, frozenset(databases) or None)


def _sqlalchemy_target(target):
    try:
        import sqlalchemy as sa
    except ImportError:
        return None

    sa_table = None
    if isinstance(target, sa.Table):
        sa_table = target
    elif isinstance(target, type):
        mapper = sa.inspect(target, raiseerr=False)
        if mapper is not None and getattr(mapper, "local_table", None) is not None:
            if mapper.inherits is not None and mapper.local_table is mapper.inherits.local_table:
                base = mapper.inherits.class_.__name__
                raise ValueError(
                    f"{target.__name__} shares the {mapper.local_table.name!r} table with {base} (single-table "
                    f"inheritance), so its queries can't be told apart; target {mapper.local_table.name!r} instead"
                )
            sa_table = mapper.local_table
    if sa_table is None:
        return None
    name = f"{sa_table.schema}.{sa_table.name}" if sa_table.schema else sa_table.name
    return Table(name)
