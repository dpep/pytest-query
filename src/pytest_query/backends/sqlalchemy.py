"""SQLAlchemy: every statement any Engine (sync or async) sends to a cursor,
on every thread."""

from __future__ import annotations

import threading
import weakref
from collections import Counter

from .. import capture
from ..query import Table


def install() -> bool:
    try:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine
    except ImportError:
        return False

    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
    return True


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if not capture._active:
        return
    capture.record(statement, parameters, executemany, _database(conn.engine), outer_frame=_awaiting_frame())


_names: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # engine => its name
_names_taken: Counter = Counter()
_names_lock = threading.Lock()


def _database(engine) -> str:
    """A name for each engine: its database, or driver for an in-memory one,
    with #2, #3... for later engines of the same name, so two engines'
    queries are never one database's."""
    with _names_lock:
        name = _names.get(engine)
        if name is None:
            base = engine.url.database or engine.url.drivername
            _names_taken[base] += 1
            count = _names_taken[base]
            name = _names[engine] = base if count == 1 else f"{base}#{count}"
        return name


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
