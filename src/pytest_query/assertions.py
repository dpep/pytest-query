"""The assertions. Each is a context manager (and decorator) that captures the
block's queries and checks them when the block exits.

Every target normalizes to a key, a Table or a compiled regex over the SQL,
with an expected count: an int, a (min, max) tuple, or None ("at least once").
"""

from __future__ import annotations

import contextlib
import copy
import difflib
import functools
import inspect
import re
import sys
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from types import TracebackType
from typing import Any, Never, TypeAlias, TypeVar, cast

from . import formatter as F
from .capture import capture
from .queries import Queries, check_pattern
from .query import Pattern, Table, Target, hide_own_errors, is_pattern, same_table, table

__all__ = [
    "assert_n_plus_one",
    "assert_no_n_plus_one",
    "assert_no_queries",
    "assert_no_writes",
    "assert_only_queries",
    "assert_queries",
    "assert_writes",
]

#: An exact count, or (min, max) with None for no limit.
Count: TypeAlias = "int | tuple[int | None, int | None]"
#: Targets, or a dict of target => count.
Targets: TypeAlias = "Target | Mapping[Any, Count]"

_F = TypeVar("_F", bound=Callable[..., Any])

__tracebackhide__ = hide_own_errors


# --- public API ----------------------------------------------------------


def assert_queries(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    between: tuple[int | None, int | None] | None = None,
    matching: Pattern | None = None,
) -> _QueryAssertion:
    """The block queries the database, or each target at least once.

    A target is a table name, a model, or a compiled regex searched in the
    SQL. Give one count (exactly, at_least, at_most, between) for the whole
    block or a single target, or per-target counts in a dict::

        with assert_queries(): ...
        with assert_queries("users", Order): ...
        with assert_queries(Order, exactly=2): ...
        with assert_queries(at_most=5): ...
        with assert_queries({"users": 1, Order: (1, 3)}): ...
    """
    counts = {"exactly": exactly, "at_least": at_least, "at_most": at_most, "between": between}
    return _QueryAssertion("assert_queries", targets, counts=counts, matching=matching)


def assert_no_queries(*targets: Target, matching: Pattern | None = None) -> _QueryAssertion:
    """The block makes no queries, or none on any of the targets."""
    return _QueryAssertion("assert_no_queries", targets, negate=True, matching=matching)


def assert_only_queries(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    between: tuple[int | None, int | None] | None = None,
    matching: Pattern | None = None,
) -> _QueryAssertion:
    """Like assert_queries, and every query is on a listed table or matches
    a listed pattern. Give a table a (0, None) count to allow it without
    requiring it."""
    if matching is not None:
        pattern = matching if is_pattern(matching) else re.compile(re.escape(matching))
        raise ValueError(
            "assert_only_queries can't be narrowed with matching; to also allow queries matching a pattern, "
            f"list it as a target: assert_only_queries(..., {_literal(pattern)})"
        )
    counts = {"exactly": exactly, "at_least": at_least, "at_most": at_most, "between": between}
    return _QueryAssertion("assert_only_queries", targets, counts=counts, only=True)


def assert_writes(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    between: tuple[int | None, int | None] | None = None,
    matching: Pattern | None = None,
) -> _QueryAssertion:
    """Like assert_queries, counting only inserts, updates and deletes. A table
    target counts only statements that write it."""
    counts = {"exactly": exactly, "at_least": at_least, "at_most": at_most, "between": between}
    return _QueryAssertion("assert_writes", targets, counts=counts, writes=True, matching=matching)


def assert_no_writes(*targets: Target, matching: Pattern | None = None) -> _QueryAssertion:
    """The block writes nothing, or nothing to any of the targets."""
    return _QueryAssertion("assert_no_writes", targets, negate=True, writes=True, matching=matching)


def assert_n_plus_one(
    *targets: Never,
    on: Target | Collection[Target] | None = None,
    exclude: Target | Collection[Target] | None = None,
    matching: Pattern | None = None,
) -> _NPlusOneAssertion:
    """The block runs the same read two or more times from the same call
    stack: an N+1. Pins a known N+1, so its fix gets noticed."""
    _refuse_positional("assert_n_plus_one", targets)
    return _NPlusOneAssertion("assert_n_plus_one", on=on, exclude=exclude, matching=matching, negate=False)


def assert_no_n_plus_one(
    *targets: Never,
    on: Target | Collection[Target] | None = None,
    exclude: Target | Collection[Target] | None = None,
    matching: Pattern | None = None,
) -> _NPlusOneAssertion:
    """The block has no N+1. ``on`` narrows to N+1s touching these targets,
    ``exclude`` leaves out the ones touching these, and ``matching`` narrows
    by SQL."""
    _refuse_positional("assert_no_n_plus_one", targets)
    return _NPlusOneAssertion("assert_no_n_plus_one", on=on, exclude=exclude, matching=matching, negate=True)


# --- shared --------------------------------------------------------------


def _key(target):
    """A regex stays a pattern; anything else is a Table."""
    return target if is_pattern(target) else table(target)


def _hit(query, key, writes=False) -> bool:
    if is_pattern(key):
        return key.search(query.sql_without_comments) is not None
    return query.touches(key, writes=writes)


def _literal(key) -> str:
    """A key as written in a call: 'users', re.compile('x')."""
    return repr(key) if is_pattern(key) else repr(key.name)


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _range(value) -> tuple[int, int | None] | None:
    """A (min, max) count, None for no limit on either side, as (min, max)
    with min an int; None if it isn't one."""
    if not (isinstance(value, tuple) and len(value) == 2 and all(b is None or _int(b) for b in value)):
        return None
    lo, hi = value[0] or 0, value[1]
    return (lo, hi) if hi is None or lo <= hi else None


class _Assertion(contextlib.ContextDecorator):
    names: list[str]  # the targets given as table names

    def __call__(self, func: _F) -> _F:
        """As a decorator, each call of func is its own block, checked when
        the call returns, or a generator finishes. A block counts every query
        made while it is open, so an outer call's block also counts its
        recursive calls' queries, and other threads'."""
        if isinstance(func, (classmethod, staticmethod)):
            return cast("_F", type(func)(self(func.__func__)))
        if sys.version_info >= (3, 15):
            return super().__call__(func)
        return _decorate(self, func)

    def _recreate_cm(self) -> _Assertion:
        # ContextDecorator's hook for a fresh context manager per call
        return copy.copy(self)

    def __enter__(self) -> Queries:
        _refuse_typos(self.names)
        self._capture = capture()
        self.queries = self._capture.__enter__()
        return self.queries

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._capture.__exit__(exc_type, exc, tb)
        if exc_type is not None:
            return
        message = self._check(self.queries)
        if message:
            raise AssertionError(message)

    def _check(self, queries: Queries) -> str | None:
        raise NotImplementedError


def _known_tables(*, fresh=False):
    from . import backends

    return backends.known_tables(fresh=fresh)


def _refuse_typos(names):
    """A table name the database doesn't know, but close to one it does, is a
    typo, which would pass any count that allows zero. A name close to none
    passes: system catalogs, temporary tables and other schemas go unlisted."""
    if not names:
        return
    known = _known_tables()
    for name in names:
        guess = known and _guess(name, known)
        if guess and not _known(name, _known_tables(fresh=True) or ()):
            pattern = rf"\b{re.escape(name)}\b"
            raise ValueError(
                f"{name!r} names no known table; did you mean {guess!r}? "
                f"To target it anyway, use a compiled regex: re.compile(r'{pattern}')"
            )


def _known(name, known) -> bool:
    return any(same_table(name, k) for k in known)


def _guess(name, known) -> str | None:
    """The known table name most likely misspells; None if name is known or
    close to none. Case is ignored, as it is in unquoted SQL names."""
    if _known(name, known):
        return None
    bare = {k.rsplit(".", 1)[-1].lower(): k for k in known}
    close = difflib.get_close_matches(name.rsplit(".", 1)[-1].lower(), bare, n=1)
    return bare[close[0]] if close else None


def _decorate(cm: _Assertion, func: _F) -> _F:
    """ContextDecorator.__call__ from Python 3.15, which runs coroutine and
    generator functions' bodies inside the block."""
    wrapper = functools.wraps(func)
    if inspect.isasyncgenfunction(func):

        async def asyncgen_inner(*args, **kwargs):
            with cm._recreate_cm():
                async with contextlib.aclosing(func(*args, **kwargs)) as gen:
                    async for value in gen:
                        yield value

        return cast("_F", wrapper(asyncgen_inner))
    if inspect.iscoroutinefunction(func):

        async def async_inner(*args, **kwargs):
            with cm._recreate_cm():
                return await func(*args, **kwargs)

        return cast("_F", wrapper(async_inner))
    if inspect.isgeneratorfunction(func):

        def gen_inner(*args, **kwargs):
            with cm._recreate_cm(), contextlib.closing(func(*args, **kwargs)) as gen:
                return (yield from gen)

        return cast("_F", wrapper(gen_inner))

    def inner(*args, **kwargs):
        with cm._recreate_cm():
            return func(*args, **kwargs)

    return cast("_F", wrapper(inner))


# --- query / only / writes -----------------------------------------------


class _QueryAssertion(_Assertion):
    def __init__(self, name, targets, counts=None, negate=False, only=False, writes=False, matching=None):
        self.name = name
        self.negate = negate
        self.only = only
        self.writes = writes
        self.pattern = check_pattern(matching) if matching is not None else None
        self.expected = {}  # key => count
        self.total = None
        self.dict_given = False
        self.names = []

        for target in targets:
            if isinstance(target, Mapping):
                self.dict_given = self.dict_given or bool(target)
                for t, count in target.items():
                    self._expect(t, self._validate_count(t, count))
            else:
                self._expect(target, None)

        if only and not self.expected:
            raise ValueError(
                "assert_only_queries needs at least one table or pattern; use assert_no_queries() to forbid every query"
            )

        given = {k: v for k, v in (counts or {}).items() if v is not None}
        if given:
            self._set_count(given)

    # --- setup -------------------------------------------------------

    def _expect(self, target, count):
        if isinstance(target, str):
            self.names.append(target)
        key = _key(target)
        listed = any(key == other if is_pattern(key) else key.overlaps(other) for other in self.expected)
        if listed:
            raise ValueError(f"{key!r} is listed more than once")
        self.expected[key] = count

    def _validate_count(self, target, count):
        if _int(count):
            return count
        bounds = _range(count)
        if bounds:
            return bounds
        raise ValueError(
            f"count for {target!r} must be a non-negative int or a (min, max) tuple, max None for no limit, "
            f"got {count!r}"
        )

    def _set_count(self, given):
        if self.dict_given or len(self.expected) > 1:
            example = ", ".join(f"{_literal(k)}: {self._count_literal(given)}" for k in self.expected)
            raise ValueError(
                f"a count applies to one target; put per-target counts in a dict instead, e.g. "
                f"{self.name}({{{example}}})"
            )

        bounds = []
        for kwarg, value in given.items():
            if kwarg == "between":
                between = _range(value)
                if not between:
                    raise ValueError(
                        f"between needs a (min, max) tuple of non-negative ints, the smaller first, None for no limit, "
                        f"got {value!r}"
                    )
                bounds.append(between)
            else:
                if not _int(value):
                    hint = f"; for a range, use between={value!r}" if isinstance(value, tuple) else ""
                    raise ValueError(f"{kwarg} must be a non-negative int, got {value!r}{hint}")
                bounds.append({"exactly": (value, value), "at_least": (value, None), "at_most": (0, value)}[kwarg])

        if len(bounds) > 1:
            self._refuse_two_counts(given, bounds)

        lo, hi = bounds[0]
        count = lo if lo == hi else (lo, hi)
        if self.expected:
            self.expected[next(iter(self.expected))] = count
        else:
            self.total = count

    def _refuse_two_counts(self, given, bounds):
        """Two counts would leave which one wins unclear. When both can hold,
        name the one count that says so."""
        written = ", ".join(f"{k}={v!r}" for k, v in given.items())
        head = f"{self.name} takes one count, and got {written}"
        lo = max(b[0] for b in bounds)
        highs = [b[1] for b in bounds if b[1] is not None]
        hi = min(highs) if highs else None
        if hi is not None and lo > hi:
            raise ValueError(f"{head}, which can't both hold; give it one count")
        if lo == hi:
            raise ValueError(f"{head}; use exactly={lo}")
        if hi is None:
            raise ValueError(f"{head}; use at_least={lo}")
        if lo == 0:
            raise ValueError(f"{head}; use at_most={hi}")
        raise ValueError(f"{head}; use between=({lo}, {hi})")

    @staticmethod
    def _count_literal(given):
        kwarg, value = next(iter(given.items()))
        return {"exactly": repr(value), "at_least": f"({value!r}, None)", "at_most": f"(0, {value!r})"}.get(
            kwarg, repr(value)
        )

    # --- checking ----------------------------------------------------

    def _check(self, queries):
        self.all = queries
        scope = queries.writes if self.writes else queries
        if self.pattern is not None:
            scope = scope.matching(self.pattern)
        self.scope = scope
        return self._negative() if self.negate else self._positive()

    def _hits(self, key):
        return [q for q in self.scope if _hit(q, key, self.writes)]

    def _positive(self):
        if not self.expected:
            self.marked = list(self.scope)
            if _satisfied(self.total, len(self.scope)):
                return None
            return self._failure()

        self.actual = {key: len(self._hits(key)) for key in self.expected}
        self.failing = [key for key, count in self.expected.items() if not _satisfied(count, self.actual[key])]
        self.unlisted = [q for q in self.scope if not self._listed(q)] if self.only else []
        self.marked = [
            q
            for q in self.scope
            if any(q is u for u in self.unlisted) or any(_hit(q, key, self.writes) for key in self.failing)
        ]
        if not self.failing and not self.unlisted:
            return None
        return self._failure()

    def _negative(self):
        if self.expected:
            self.marked = [q for q in self.scope if any(_hit(q, key, self.writes) for key in self.expected)]
        else:
            self.marked = list(self.scope)
        if not self.marked:
            return None

        head = f"expected block not to {self._verb()} {self._object('or')}"
        if not self.all:
            return f"{head}, but no queries were made"
        if not self.expected and not self._narrowed():
            observed = f"it made {F.pluralize(len(self.marked), 'query')}"
        else:
            observed = f"{len(self.marked)} of {F.pluralize(len(self.all), 'query')} did"
        return f"{head}, but {observed}\n{self._listing()}"

    def _listed(self, query) -> bool:
        """A query is listed if it matches a listed pattern, or touches only
        listed tables. With no tables, only a read (SELECT 1) is harmless;
        DDL and the unparsed are not."""
        if any(is_pattern(key) and key.search(query.sql_without_comments) for key in self.expected):
            return True
        if not query.tables:
            return query.is_read
        return all(self._listed_table(t, query.database) for t in query.tables)

    def _listed_table(self, name, database) -> bool:
        return any(
            isinstance(key, Table) and key.matches_database(database) and same_table(key.name, name)
            for key in self.expected
        )

    # --- messages ----------------------------------------------------

    def _failure(self):
        head = f"expected block to {self._verb()} {self._object('and')}"
        if not self.all:
            return f"{head}, but no queries were made"
        if self.only or len(self.expected) > 1:
            return f"{head}\n{self._summary()}\n{self._listing()}"
        return f"{head}, but {self._observed()}\n{self._listing()}"

    def _summary(self):
        lines = []
        for key, count in self.expected.items():
            if key in self.failing:
                elsewhere = self._elsewhere(key)
                status = f"expected {_phrase(count if count is not None else (1, None))}"
                status += f"; {elsewhere}" if elsewhere else ""
            else:
                status = "ok"
            lines.append(f"  {_label(key)}: {self.actual[key]} ({status})")

        databases = F.several_databases(self.all)
        unlisted = Counter()
        for q in self.unlisted:
            names = ["(no tables)"] if not q.tables else [t for t in q.tables if not self._listed_table(t, q.database)]
            for name in names:
                unlisted[F.with_database(name, q, databases)] += 1
        lines += [f"  {name}: {n} (not listed)" for name, n in unlisted.items()]
        return "\n".join(lines)

    def _listing(self):
        return F.listing(self.all, marked=self.marked)

    def _observed(self):
        noun = ("matching " if self.pattern is not None else "") + ("write" if self.writes else "query")
        if not self.expected:
            return f"it made {F.pluralize(len(self.scope), noun)}"

        key = next(iter(self.expected))
        actual = self.actual[key]
        if is_pattern(key):
            return f"{F.pluralize(actual, noun)} matched {key!r}"
        if self.pattern is not None:
            observed = f"it made {F.pluralize(actual, noun)} {'to' if self.writes else 'on'} {key!r}"
        else:
            observed = f"it {'wrote to' if self.writes else 'queried'} {key!r} {F.pluralize(actual, 'time')}"
        elsewhere = self._elsewhere(key)
        if elsewhere:
            observed += f" on {', '.join(sorted(key.databases))} ({elsewhere})"
        return observed

    def _elsewhere(self, key) -> str:
        """For a model, its table's queries on databases its router doesn't
        send it to: "1 on default"."""
        if is_pattern(key) or key.databases is None:
            return ""
        anywhere = Table(key.name)
        counts = Counter(
            q.database for q in self.scope if q.touches(anywhere, writes=self.writes) and not _hit(q, key, self.writes)
        )
        return ", ".join(f"{n} on {database}" for database, n in counts.items())

    def _narrowed(self):
        return self.writes or self.pattern is not None

    def _verb(self):
        if self.writes:
            return "write to"
        return "only query" if self.only else "query"

    def _object(self, joiner):
        """What the block should query: "the database", or the targets, then
        the narrowing, then the count."""
        matching = f" matching {self.pattern!r}" if self.pattern is not None else ""
        if not self.expected:
            count = f" {_phrase(self.total)}" if self.total is not None else ""
            return f"the database{matching}{count}"
        if all(count is None for count in self.expected.values()):
            return f"{F.sentence((repr(k) for k in self.expected), joiner)}{matching}"
        if len(self.expected) == 1:
            key, count = next(iter(self.expected.items()))
            return f"{key!r}{matching} {_phrase(count)}"

        words = [
            f"{key!r} {_phrase(count if count is not None else (1, None))}" for key, count in self.expected.items()
        ]
        counting = f", counting queries{matching}" if self.pattern is not None else ""
        return f"{F.sentence(words, joiner)}{counting}"


def _satisfied(count, actual) -> bool:
    if count is None:
        return actual > 0
    if isinstance(count, tuple):
        lo, hi = count
        return actual >= lo and (hi is None or actual <= hi)
    return actual == count


def _label(key):
    """Summary label: tables bare, patterns as written."""
    return repr(key) if is_pattern(key) else key.name


def _phrase(count) -> str:
    if isinstance(count, int):
        return f"exactly {F.pluralize(count, 'time')}"
    lo, hi = count
    lo = lo or 0
    if hi is None:
        return "any number of times" if lo == 0 else f"at least {F.pluralize(lo, 'time')}"
    if lo == 0:
        return f"at most {F.pluralize(hi, 'time')}"
    if lo == hi:
        return f"exactly {F.pluralize(lo, 'time')}"
    return f"{lo} to {hi} times"


# --- N+1 -----------------------------------------------------------------


def _refuse_positional(name, targets):
    if targets:
        written = ", ".join(t.__name__ if isinstance(t, type) else repr(t) for t in targets)
        on = written if len(targets) == 1 else f"[{written}]"
        raise ValueError(f"{name} takes its targets as on=: {name}(on={on})")


class _NPlusOneAssertion(_Assertion):
    def __init__(self, name, on, exclude, matching, negate):
        self.name = name
        self.negate = negate
        self.on = self._keys("on", on)
        self.exclude = self._keys("exclude", exclude)
        self.names = [t for t in (*self._listed(on), *self._listed(exclude)) if isinstance(t, str)]
        self.pattern = check_pattern(matching) if matching is not None else None

    @staticmethod
    def _listed(targets):
        if targets is None:
            return []
        return targets if isinstance(targets, (list, tuple, set, frozenset)) else [targets]

    @classmethod
    def _keys(cls, kwarg, targets):
        if targets is None:
            return []
        targets = cls._listed(targets)
        if not targets:
            raise ValueError(f"{kwarg} needs at least one table, model or pattern")
        return [_key(t) for t in targets]

    def _check(self, queries):
        all_groups = queries.n_plus_ones()
        groups = [g for g in all_groups if self._wanted(g)]

        if self.negate:
            if not groups:
                return None
            return f"expected block not to {self._description()}, but found {len(groups)}:\n{_groups(groups)}"

        if groups:
            return None
        head = f"expected block to {self._description()}"
        if not queries:
            return f"{head}, but no queries were made"
        if not all_groups:
            fixed = "The N+1 looks fixed: assert_no_n_plus_one would keep it that way"
            return f"{head}, but {self._no_repeats(queries)}\n{fixed}\n{F.listing(queries)}"
        return f"{head}, but found {len(all_groups)} elsewhere:\n{_groups(all_groups)}"

    def _wanted(self, group) -> bool:
        if self.on and not self._touches(group, self.on):
            return False
        if self.exclude and self._touches(group, self.exclude):
            return False
        return self.pattern is None or bool(group.matching(self.pattern))

    @staticmethod
    def _touches(group, keys) -> bool:
        return any(_hit(q, key) for q in group for key in keys)

    def _description(self):
        desc = "cause N+1 queries"
        if self.on:
            desc += f" on {F.sentence((repr(k) for k in self.on), 'or')}"
        if self.pattern is not None:
            desc += f" matching {self.pattern!r}"
        if self.exclude:
            desc += f" (ignoring those on {F.sentence((repr(k) for k in self.exclude), 'or')})"
        return desc

    @staticmethod
    def _no_repeats(queries):
        """The listing shows repeats; say why they didn't count."""
        by_fingerprint = Counter(q.fingerprint for q in queries.reads)
        repeated = sum(n for n in by_fingerprint.values() if n > 1)
        if not repeated:
            return "no query repeated"
        if any(not q.call_stack for q in queries.reads):
            return (
                f"{repeated} identical queries came from different call stacks, databases or requests, "
                "or had no call site in your code"
            )
        return f"{repeated} identical queries came from different call stacks, databases or requests"


def _groups(groups):
    return "\n".join(F.group(g) for g in groups)
