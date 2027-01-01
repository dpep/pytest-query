"""Django: every query through a connection's cursor, on every database and
thread, and one run per request (and per Celery task, when Celery is
installed) for N+1 detection."""

from __future__ import annotations

from .. import capture
from ..errors import hide_own_errors
from ..targets import Column, Table

__tracebackhide__ = hide_own_errors


def install() -> bool:
    try:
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

    _hook_requests()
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


def known_tables() -> set[str]:
    """The models' tables, auto-created ones (an M2M's) included."""
    return {_db_table(model._meta) for model in _models()}


def models_named(name: str) -> list[type]:
    """The models with this class name, or this label ignoring case, as Django
    does. A proxy counts as the model it shares its table with."""
    return [
        model._meta.concrete_model
        for model in _models()
        if model.__name__ == name or model._meta.label_lower == name.lower()
    ]


def _models():
    try:
        from django.apps import apps
        from django.conf import settings
    except ImportError:
        return []
    if not (settings.configured and apps.models_ready):
        return []
    return apps.get_models(include_auto_created=True)


def _db_table(meta) -> str:
    """The table as SQL names it: Django's schema trick, db_table =
    'reporting"."orders', is reporting.orders."""
    return meta.db_table.replace('"', "").replace("`", "")


def _hook_requests():
    """A request is one run, from the handler to the last chunk it streams.
    Its request_started and request_finished signals don't pair: a response
    closed twice finishes twice, and an unread stream never finishes."""
    from django.core.handlers.base import BaseHandler

    get_response = BaseHandler.get_response
    get_response_async = BaseHandler.get_response_async

    def _get_response(self, request):
        with capture.run() as run:
            response = get_response(self, request)
        return _streamed_in(response, run)

    async def _get_response_async(self, request):
        with capture.run() as run:
            response = await get_response_async(self, request)
        return _streamed_in(response, run)

    _get_response.__wrapped__ = get_response
    _get_response_async.__wrapped__ = get_response_async
    BaseHandler.get_response = _get_response
    BaseHandler.get_response_async = _get_response_async


def _streamed_in(response, run):
    """A streaming response's queries run as it's read, after the handler
    returns: read it in the request's run."""
    if response.streaming:
        content = response.streaming_content
        response.streaming_content = _read_in(content, run) if response.is_async else _read_in_sync(content, run)
    return response


def _read_in_sync(chunks, run):
    chunks = iter(chunks)
    while True:
        with capture.run(run):
            chunk = next(chunks, _DONE)
        if chunk is _DONE:
            return
        yield chunk


async def _read_in(chunks, run):
    chunks = aiter(chunks)
    while True:
        with capture.run(run):
            chunk = await anext(chunks, _DONE)
        if chunk is _DONE:
            return
        yield chunk


_DONE = object()


def _hook_celery():
    try:
        from celery import signals
    except ImportError:
        return
    tokens = {}  # task id => its run's token

    def prerun(task_id=None, **_):
        tokens[task_id] = capture.begin_run()

    def postrun(task_id=None, **_):
        token = tokens.pop(task_id, None)
        if token is not None:
            capture.end_run(token)

    signals.task_prerun.connect(prerun, weak=False, dispatch_uid="pytest_query.task_prerun")
    signals.task_postrun.connect(postrun, weak=False, dispatch_uid="pytest_query.task_postrun")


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
            f"{name} is a proxy for {concrete.__name__} and shares its {_db_table(meta)!r} table, so its queries "
            f"can't be told apart; target {concrete.__name__} or {_db_table(meta)!r} instead"
        )

    databases = set()
    for route in (router.db_for_read, router.db_for_write):
        try:
            databases.add(route(target))
        except Exception:  # noqa: BLE001, S110 - a user's router may need hints we can't give; any database then
            pass
    return Table(_db_table(meta), frozenset(databases) or None)


def column(target) -> Column | None:
    """A model field's column, from the field or the model's attribute for it."""
    try:
        from django.db.models import Field
        from django.db.models.query_utils import DeferredAttribute
    except ImportError:
        return None
    field = target.field if isinstance(target, DeferredAttribute) else target
    if not isinstance(field, Field) or not hasattr(field, "model"):
        return None
    if field.many_to_many or field.column is None:  # Django 5.2 gives an M2M a column name
        raise ValueError(f"{field.model.__name__}.{field.name} has no column of its own")
    return Column(table(field.model), field.column, f"{field.model.__name__}.{field.attname}")
