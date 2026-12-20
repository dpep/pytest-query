"""Django: every query through a connection's cursor, on every database and
thread, and one run per request (and per Celery task, when Celery is
installed) for N+1 detection."""

from __future__ import annotations

from .. import capture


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
            capture.record(sql, params, many, getattr(self.db, "alias", None))
        return original(self, sql, params, many, executor)

    _execute_with_wrappers.__wrapped__ = original
    utils.CursorWrapper._execute_with_wrappers = _execute_with_wrappers

    signals.request_started.connect(_begin_run, dispatch_uid="pytest_query.request_started")
    signals.request_finished.connect(_end_run, dispatch_uid="pytest_query.request_finished")
    _hook_celery()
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
