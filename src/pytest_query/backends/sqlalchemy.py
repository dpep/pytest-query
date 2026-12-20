"""SQLAlchemy: every statement any Engine (sync or async) sends to a cursor,
on every thread."""

from __future__ import annotations

import os
import weakref

from .. import capture
from ..query import Table, hide_own_errors

__tracebackhide__ = hide_own_errors


def install() -> bool:
    try:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine
    except ImportError:
        return False

    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(Engine, "engine_connect", _saw)
    return True


_engines: weakref.WeakSet = weakref.WeakSet()  # every engine that has connected, for known_tables


def _saw(conn):
    _engines.add(conn.engine)


def known_tables() -> set[str] | None:
    """The mapped models' tables and the tables of every engine seen so far
    and still referenced; None if one can't be read."""
    try:
        from sqlalchemy import inspect
        from sqlalchemy.orm.mapper import _all_registries  # what clear_mappers() reads
    except ImportError:
        return set()
    names = {table.fullname for registry in _all_registries() for table in registry.metadata.tables.values()}
    engines = {engine.pool: engine for engine in list(_engines)}  # execution_options() copies share a pool
    if any(engine.dialect.is_async for engine in engines.values()):
        return None  # reading one from sync code resets, and can drop, its pooled connection
    try:
        with capture.unrecorded():
            for engine in engines.values():
                inspector = inspect(engine)
                for schema in inspector.get_schema_names():
                    prefix = "" if schema == inspector.default_schema_name else f"{schema}."
                    names.update(prefix + name for name in inspector.get_table_names(schema))
                    names.update(prefix + name for name in inspector.get_view_names(schema))
    except Exception:  # noqa: BLE001 - any failure leaves the tables unknown
        return None
    return names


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
