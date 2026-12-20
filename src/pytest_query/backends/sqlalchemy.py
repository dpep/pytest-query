"""SQLAlchemy: every statement any Engine (sync or async) sends to a cursor,
on every thread."""

from __future__ import annotations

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
    url = conn.engine.url
    capture.record(statement, parameters, executemany, url.database or url.drivername, outer_frame=_awaiting_frame())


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
