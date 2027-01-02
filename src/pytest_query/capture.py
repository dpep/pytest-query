"""Capturing a block's queries.

Backends (Django, SQLAlchemy) hook their ORM once, globally, and hand every
query to ``record``. While no capture is active, ``record`` returns at once.
"""

from __future__ import annotations

import functools
import itertools
import os
import re
import site
import sys
import sysconfig
import threading
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from . import sql as SQL
from .block import Block
from .errors import hide_own_errors
from .queries import Queries
from .query import Query
from .targets import Pattern, check_pattern, matcher

__all__ = ["begin_run", "capture_queries", "end_run", "ignore_for_run", "ignore_queries", "record", "run"]

__tracebackhide__ = hide_own_errors

# Queries that don't count: transactions (BEGIN, COMMIT, ROLLBACK and
# savepoints) never do, nor any matching these patterns, for the whole run or in
# an open ignore_queries block. Searched in the SQL with its comments, so a
# query-log tag can be ignored.
_ignored_for_run: tuple[Pattern, ...] = ()
_ignoring: list[ignore_queries] = []

_TRANSACTION = re.compile(
    r"\A\s*(?:BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|END|START\s+TRANSACTION)\b",
    re.IGNORECASE,
)

# Counted for a failure to mention: Django's assertNumQueries counts them. Not
# BEGIN and COMMIT, which drivers may run without a cursor, so unseen here.
_SAVEPOINT = re.compile(r"\A\s*(?:SAVEPOINT|RELEASE|ROLLBACK\s+TO)\b", re.IGNORECASE)

_active: list[capture_queries] = []
_lock = threading.Lock()  # guards _active and _ignoring
_installed = False
_install_lock = threading.Lock()


class _LiveQueries(Queries):
    """The Queries a capture yields: filled in as the block runs, fixed once
    it exits."""

    def __init__(self) -> None:
        super().__init__()
        self._items: list[Query] = []
        self._queries = self._items

    def _append(self, query: Query) -> None:
        self._items.append(query)

    def _close(self) -> None:
        self._queries = tuple(self._items)


class capture_queries:
    """Captures the queries the block makes, on every database and thread,
    until it exits. Yields a Queries that fills in as the block runs."""

    _owner: object = None  # the assertion that opened it, if one did

    def __enter__(self) -> Queries:
        _install()
        with _lock:
            owner = self._owner or self
            if any((active._owner or active) is owner for active in _active):
                name = getattr(owner, "name", "capture_queries")
                raise RuntimeError(f"this {name}() is already open; call it again for a nested block")
            self._queries = _LiveQueries()
            self.ignored: Counter[str] = Counter()  # by the pattern, as written
            self.savepoints = 0
            _active.append(self)
        return self._queries

    def __exit__(self, *_: object) -> None:
        with _lock:
            _active.remove(self)
            self._queries._close()


def record(sql, params=None, many=False, database=None, outer_frame=None):
    """Called by a backend for every query, on the thread that runs it.
    outer_frame: where the caller's stack goes on when the query runs on a
    stack of its own, such as a greenlet's."""
    if not _active:
        return
    sql = SQL.normalize(sql)
    statement = SQL.strip_comments(sql)
    if _TRANSACTION.match(statement):
        if _SAVEPOINT.match(statement):
            with _lock:
                for active in _active:
                    active.savepoints += 1
        return
    ignored_by = _ignored_by(sql)
    if ignored_by is not None:
        with _lock:
            for active in _active:
                active.ignored[repr(ignored_by)] += 1
        return

    frames = _run_frames(outer_frame)
    query = Query(
        sql=sql,
        params=params,
        _many=bool(many),
        database=database,
        stack=_stack(frames),
        thread=threading.get_ident(),
        _run=_run.get(),
        _issuer=_issuer(frames),
    )
    # under the lock, so nothing lands in a capture after it closes
    with _lock:
        for active in _active:
            active._queries._append(query)


# --- ignore --------------------------------------------------------------


def _ignored_by(sql: str) -> Pattern | None:
    with _lock:
        patterns = [*_ignored_for_run, *(p for block in _ignoring for p in block._patterns)]
    return next((pattern for pattern in patterns if matcher(pattern)(sql)), None)


def ignore_for_run(patterns: Iterable[str]) -> None:
    """Ignores queries matching these patterns from now on, in place of any
    set before."""
    global _ignored_for_run
    _ignored_for_run = tuple(check_pattern(p) for p in patterns)


class ignore_queries(Block):
    """Ignores more queries inside the block, on every thread: each pattern a
    str found in the SQL, or a compiled regex searched in it. Also a
    decorator."""

    def __init__(self, *patterns: Pattern):
        self._patterns = tuple(check_pattern(p) for p in patterns)

    def __enter__(self) -> None:
        with _lock:
            _ignoring.append(self)

    def __exit__(self, *_: object) -> None:
        # not restoring what was there: decorated coroutines can overlap
        with _lock:
            _ignoring.remove(self)


# --- runs: one request or task -------------------------------------------

# the run in progress: a task run eagerly inside a request is its own run,
# and resetting its token resumes the request's
_run: ContextVar[int | None] = ContextVar("pytest_query_run", default=None)
_run_ids = itertools.count(1)


def begin_run(run: int | None = None) -> Token[int | None]:
    """Starts a unit of work (a request or a task), or resumes one by its id.
    Queries made in one are kept apart from queries made in another when
    finding N+1s. Pass the token to end_run."""
    return _run.set(run or next(_run_ids))


def end_run(token: Token[int | None]) -> None:
    _run.reset(token)


@contextmanager
def run(run: int | None = None) -> Iterator[int]:
    """A run for the block: a new one, or the one with this id."""
    token = begin_run(run)
    try:
        yield _run.get()
    finally:
        end_run(token)


# --- stack ---------------------------------------------------------------

_PACKAGE_DIR = os.path.dirname(os.path.realpath(__file__)) + os.sep
_ROOT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "manage.py", "pytest.ini", "tox.ini", ".git")
_LAUNCHERS = (
    f"{os.sep}_pytest{os.sep}",
    f"{os.sep}pluggy{os.sep}",
    f"{os.sep}unittest{os.sep}",
    os.path.join("django", "test", "runner.py"),
    os.path.join("django", "core", "management") + os.sep,
)


def _find_root() -> str:
    start = os.path.realpath(os.getcwd())
    path = start
    while True:
        if any(os.path.exists(os.path.join(path, m)) for m in _ROOT_MARKERS):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            return start
        path = parent


#: Frames under this directory are shown relative to it.
project_root = _find_root()


def _library_dirs():
    dirs = set()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        path = sysconfig.get_paths().get(key)
        if path:
            dirs.add(os.path.realpath(path))
    try:
        dirs.update(os.path.realpath(p) for p in site.getsitepackages())
    except AttributeError:  # some virtualenvs
        pass
    user = getattr(site, "getusersitepackages", lambda: None)()
    if user:
        dirs.add(os.path.realpath(user))
    return tuple(sorted((d + os.sep for d in dirs), key=len, reverse=True))  # site-packages can be in the stdlib's


_LIBRARY_DIRS = _library_dirs()


@functools.lru_cache(maxsize=4096)
def _real(filename: str) -> str:
    return os.path.realpath(filename)


@functools.lru_cache(maxsize=4096)
def _is_yours(path: str) -> bool:
    """A frame of your code: outside installed packages, the standard
    library and this package."""
    if path.startswith(("<", _PACKAGE_DIR)):
        return False
    if f"{os.sep}site-packages{os.sep}" in path or f"{os.sep}dist-packages{os.sep}" in path:
        return False
    return not path.startswith(_LIBRARY_DIRS)


def _display(path: str) -> str:
    """Relative to the library directory it's in, or else the project root."""
    for base in (*_LIBRARY_DIRS, project_root + os.sep):
        if path.startswith(base):
            return path.removeprefix(base)
    return path


# the frames that handed this context's work to another thread, walked at the
# hand-off: by the time the thread queries, the coroutine awaiting it is
# suspended, and a suspended frame has no f_back
_handed_from: ContextVar[tuple[tuple[str, int, str], ...]] = ContextVar("pytest_query_handed_from", default=())


@contextmanager
def handing_off() -> Iterator[None]:
    """Around handing work to a thread that runs in a copy of this context,
    as asgiref's sync_to_async does: queries there continue their call stack
    from here."""
    token = _handed_from.set(_frames(sys._getframe()) + _handed_from.get())
    try:
        yield
    finally:
        _handed_from.reset(token)


def _frames(frame) -> tuple[tuple[str, int, str], ...]:
    out = []
    while frame is not None:
        code = frame.f_code
        out.append((code.co_filename, frame.f_lineno, code.co_name))
        frame = frame.f_back
    return tuple(out)


def _run_frames(outer_frame=None) -> list[tuple[str, int, str]]:
    """Every frame that led to the query, library code's too, innermost first."""
    frames = [*_frames(sys._getframe(2)), *_frames(outer_frame), *_handed_from.get()]

    # cut whatever launched the run: the test runner and everything outward
    for i in range(len(frames) - 1, -1, -1):
        if any(marker in frames[i][0] for marker in _LAUNCHERS):
            return frames[:i]
    return frames


_DB_LAYERS = (os.path.join(f"{os.sep}django", "db") + os.sep, f"{os.sep}sqlalchemy{os.sep}")


def _issuer(frames) -> str | None:
    """The nearest frame outside the ORM, yours or a library's: what asked
    for the query. As "path:line in function"."""
    for filename, lineno, name in frames:
        path = filename if filename.startswith("<") else _real(filename)
        if not path.startswith(_PACKAGE_DIR) and not any(layer in path for layer in _DB_LAYERS):
            return f"{_display(path)}:{lineno} in {name}"
    return None


def _stack(frames) -> tuple[str, ...]:
    """Your code's frames, innermost first, as "path:line in function"."""
    out = []
    for filename, lineno, name in frames:
        path = filename if filename.startswith("<") else _real(filename)
        if _is_yours(path):
            out.append(f"{_display(path)}:{lineno} in {name}")
    return tuple(out)


# --- backends ------------------------------------------------------------


def _install():
    global _installed
    if _installed:
        return
    with _install_lock:
        if _installed:
            return
        from . import backends

        if not backends.install():
            raise RuntimeError("pytest-query needs Django or SQLAlchemy installed to capture queries")
        _installed = True
