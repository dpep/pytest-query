"""Django: every query through a connection's cursor, on every database and
thread, and one run per request (and per Celery task, when Celery is
installed) for N+1 detection."""

from __future__ import annotations

from .. import capture
from ..query import Table


def install() -> bool:
    try:
        from django.core import signals
        from django.db.backends import utils
    except ImportError:
        return False

    # CursorWrapper is the one path every query takes: execute, executemany,
    # savepoints and raw cursors, on every connection and thread. Execute
    # wrappers would be simpler, but they're per connection, and connections
    # are per thread, so a live server's queries would be missed.
    original = utils.CursorWrapper._execute_with_wrappers

    def _execute_with_wrappers(self, sql, params, many, executor):
        if capture._active:
            if many and not isinstance(params, (list, tuple)):
                params = None  # an iterator: reading it here would use it up
            # psycopg's sql.Composed and sql.SQL render against the cursor
            text = sql.as_string(self.cursor) if hasattr(sql, "as_string") else sql
            capture.record(text, params, many, getattr(self.db, "alias", None))
        return original(self, sql, params, many, executor)

    _execute_with_wrappers.__wrapped__ = original
    utils.CursorWrapper._execute_with_wrappers = _execute_with_wrappers

    signals.request_started.connect(_begin_run, dispatch_uid="pytest_query.request_started")
    signals.request_finished.connect(_end_run, dispatch_uid="pytest_query.request_finished")
    _hook_celery()
    _hook_sync_to_async()
    return True


def several_databases() -> bool | None:
    """Whether the project has more than one database; None if Django isn't
    configured."""
    try:
        from django.conf import settings
    except ImportError:
        return None
    if not settings.configured:
        return None
    return len(settings.DATABASES) > 1


def _begin_run(**_):
    capture.begin_run()


def _end_run(**_):
    capture.end_run()


def _hook_celery():
    try:
        from celery import signals
    except ImportError:
        return
    signals.task_prerun.connect(_begin_run, weak=False, dispatch_uid="pytest_query.task_prerun")
    signals.task_postrun.connect(_end_run, weak=False, dispatch_uid="pytest_query.task_postrun")


def _hook_sync_to_async():
    """The async ORM and async views run sync code in a worker thread, whose
    stack starts bare; continue it from the code that awaited."""
    try:
        from asgiref.sync import SyncToAsync
    except ImportError:
        return
    original = SyncToAsync.__call__

    async def __call__(self, *args, **kwargs):
        if not capture._active:
            return await original(self, *args, **kwargs)
        with capture.handing_off():
            return await original(self, *args, **kwargs)

    __call__.__wrapped__ = original
    SyncToAsync.__call__ = __call__


def table(target) -> Table | None:
    """A Django model's table, on the databases the router sends it to."""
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
