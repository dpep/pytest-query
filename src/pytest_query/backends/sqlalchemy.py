"""SQLAlchemy: every statement any Engine (sync or async) sends to a cursor,
on every thread."""

from __future__ import annotations

from .. import capture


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
    capture.record(statement, parameters, executemany, url.database or url.drivername)
