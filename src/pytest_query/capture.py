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
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from . import sql as SQL
from .queries import Queries
from .query import Query

__all__ = ["begin_run", "capture", "end_run", "ignore_always", "ignoring", "record", "run"]

# patterns of queries that don't count, searched in the SQL, comments included
# so a query-log tag can be ignored; transactions (BEGIN, COMMIT, ROLLBACK and
# savepoints) never count
_ignore: tuple[re.Pattern[str], ...] = ()

_TRANSACTION = re.compile(
    r"\A\s*(?:BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|END|START\s+TRANSACTION)\b",
    re.IGNORECASE,
)

_active: list[_LiveQueries] = []
_active_lock = threading.Lock()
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


@contextmanager
def capture() -> Iterator[Queries]:
    """Captures the queries the block makes, on every database and thread,
    until it exits. Yields a Queries that fills in as the block runs."""
    _install()
    queries = _LiveQueries()
    with _active_lock:
        _active.append(queries)
    try:
        yield queries
    finally:
        with _active_lock:
            # by identity: Queries compare by contents, and nested captures can match
            _active[:] = [q for q in _active if q is not queries]
            queries._close()


def record(sql, params=None, many=False, database=None, outer_frame=None):
    """Called by a backend for every query, on the thread that runs it.
    outer_frame: where the caller's stack goes on when the query runs on a
    stack of its own, such as a greenlet's."""
    if not _active or _unrecorded.get():
        return
    sql = SQL.normalize(sql)
    if _ignored(sql):
        return

    query = Query(
        sql=sql,
        params=params,
        many=bool(many),
        database=database,
        backtrace=_call_site(outer_frame),
        thread=threading.get_ident(),
        run=_run.get(),
    )
    # under the lock, so nothing lands in a capture after it closes
    with _active_lock:
        for queries in _active:
            queries._append(query)


_unrecorded: ContextVar[bool] = ContextVar("pytest_query_unrecorded", default=False)


@contextmanager
def unrecorded() -> Iterator[None]:
    """Around pytest-query's own queries: no capture records them."""
    token = _unrecorded.set(True)
    try:
        yield
    finally:
        _unrecorded.reset(token)


# --- ignore --------------------------------------------------------------


def _ignored(sql: str) -> bool:
    if _TRANSACTION.match(SQL.strip_comments(sql)):
        return True
    return any(pattern.search(sql) for pattern in _ignore)


def _compile(pattern: str | re.Pattern[str]) -> re.Pattern[str]:
    if isinstance(pattern, re.Pattern):
        return pattern
    if isinstance(pattern, str):
        return re.compile(pattern)
    raise TypeError(f"expected a str or compiled regex to ignore, got {pattern!r}")


def ignore_always(patterns) -> None:
    """Ignores queries matching these patterns from now on, in place of any
    set before."""
    global _ignore
    _ignore = tuple(_compile(p) for p in patterns)


class ignoring:
    """Ignores more queries inside the block, on every thread: each pattern a
    regex, as a str or compiled, searched in the SQL."""

    def __init__(self, *patterns: str | re.Pattern[str]):
        self._patterns = tuple(_compile(p) for p in patterns)

    def __enter__(self) -> None:
        global _ignore
        self._saved = _ignore
        _ignore = (*_ignore, *self._patterns)

    def __exit__(self, *_) -> None:
        global _ignore
        _ignore = self._saved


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


# --- call site -----------------------------------------------------------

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
    return tuple(d + os.sep for d in dirs)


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
    root = project_root + os.sep
    return path.removeprefix(root)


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


def _call_site(outer_frame=None) -> tuple:
    """Your code's frames, innermost first, as "path:line in function"."""
    frames = [*_frames(sys._getframe(2)), *_frames(outer_frame), *_handed_from.get()]

    # cut whatever launched the run: the test runner and everything outward
    for i in range(len(frames) - 1, -1, -1):
        if any(marker in frames[i][0] for marker in _LAUNCHERS):
            frames = frames[:i]
            break

    out = []
    for filename, lineno, name in frames:
        path = filename if filename.startswith("<") else _real(filename)
        if _is_yours(path):
            out.append(f"{_display(path)}:{lineno} in {name}")
    return tuple(out)


# --- backends ------------------------------------------------------------


def install() -> bool:
    """Hooks the ORMs now, rather than at the first capture, so the engines
    a test sets up are seen; whether any ORM is installed."""
    try:
        _install()
    except RuntimeError:
        return False
    return True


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
