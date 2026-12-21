"""SQLAlchemy: every statement any Engine (sync or async) sends to a cursor,
on every thread."""

from __future__ import annotations

import os

from .. import capture
from ..errors import hide_own_errors
from ..targets import Table

__tracebackhide__ = hide_own_errors


def install() -> bool:
    try:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine
    except ImportError:
        return False

    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
    return True


def known_tables() -> set[str]:
    """The tables of every mapped registry, and of classes mapped to another
    MetaData's."""
    found = set()
    for registry in _registries():
        found.update(table.fullname for table in registry.metadata.tables.values())
        found.update(table.fullname for mapper in registry.mappers for table in mapper.tables)
    return found


def models_named(name: str) -> list[type]:
    """The mapped classes with this name. A single-table-inheritance subclass
    counts as the class it shares its table with."""
    found = []
    for mapper in (m for registry in _registries() for m in registry.mappers):
        if mapper.class_.__name__ == name:
            while mapper.inherits is not None and mapper.local_table is mapper.inherits.local_table:
                mapper = mapper.inherits
            found.append(mapper.class_)
    return found


def _registries():
    try:
        from sqlalchemy.orm.mapper import _all_registries  # what clear_mappers() reads
    except ImportError:
        return ()
    return _all_registries()


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if not capture._active:
        return
    capture.record(statement, parameters, executemany, database_name(conn.engine.url), outer_frame=_awaiting_frame())


def database_name(url) -> str:
    """The database a URL reaches, by its name and host: every engine on it
    (execution_options() copies, a fresh engine per test) is one database,
    with the same short name each run. All in-memory SQLite is ":memory:"."""
    database = url.database
    if not database or database == ":memory:":
        return ":memory:" if url.get_backend_name() == "sqlite" else url.get_backend_name()
    if url.get_backend_name() == "sqlite":
        return os.path.basename(database)
    if url.host is None:
        return database
    return f"{database}@{url.host}" + (f":{url.port}" if url.port else "")


def _awaiting_frame():
    """Under asyncio, SQLAlchemy runs a statement in a greenlet whose stack
    ends where it was spawned; the code awaiting it is on the parent
    greenlet's stack."""
    try:
        from greenlet import getcurrent
    except ImportError:
        return None
    current = getcurrent()
    if getattr(current, "__sqlalchemy_greenlet_provider__", False) and current.parent is not None:
        return current.parent.gr_frame
    return None


def table(target) -> Table | None:
    """A SQLAlchemy model's or Table's table."""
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
