"""The assertions. Each is a context manager (and decorator) that captures the
block's queries and checks them when the block exits.

Every target normalizes to a key, a Table, a Column or a compiled regex over
the SQL, with an expected count: (min, max), max None for no limit, or None
("at least once").
"""

from __future__ import annotations

import copy
import difflib
import inspect
from collections import Counter
from collections.abc import Collection, Mapping
from types import TracebackType
from typing import Any, TypeAlias

from . import formatter as F
from .block import Block
from .capture import capture_queries
from .errors import hide_own_errors
from .queries import Queries
from .targets import (
    Column,
    Pattern,
    Table,
    Target,
    check_names,
    check_pattern,
    column,
    is_pattern,
    near_miss,
    same_table,
    table,
)

__all__ = [
    "assert_n_plus_one",
    "assert_no_n_plus_one",
    "assert_no_queries",
    "assert_no_writes",
    "assert_only_queries",
    "assert_only_writes",
    "assert_queries",
    "assert_writes",
]

#: An exact count, or (min, max) with None for no limit.
Count: TypeAlias = "int | tuple[int | None, int | None]"
#: Targets, or a dict of target => count.
Targets: TypeAlias = "Target | Mapping[Any, Count]"

#: What a misspelled keyword may have meant.
_OPTIONS = ("exactly", "at_least", "at_most", "matching")

__tracebackhide__ = hide_own_errors


# --- public API ----------------------------------------------------------


def assert_queries(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    matching: Pattern | None = None,
    **tables: Count,
) -> _QueryAssertion:
    """The block queries the database, or each target at least once.

    A target is a table name, a model, a Django model's field (User.email),
    or a compiled regex searched in the SQL. Count the whole block or a single
    target with exactly, or with at_least and at_most, alone or together.
    Per-target counts go in keywords for tables, or in a dict for any target::

        with assert_queries(): ...
        with assert_queries("users", Order): ...
        with assert_queries(Order, exactly=2): ...
        with assert_queries(at_most=5): ...
        with assert_queries(users=1, orders=(1, 3)): ...
        with assert_queries({User: 1, Order: (1, 3)}): ...
    """
    count = _count(exactly, at_least, at_most)
    return _QueryAssertion("assert_queries", targets, tables, count=count, matching=matching)


def assert_no_queries(*targets: Target, matching: Pattern | None = None) -> _QueryAssertion:
    """The block makes no queries, or none on any of the targets."""
    return _QueryAssertion("assert_no_queries", targets, negate=True, matching=matching)


def assert_only_queries(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    matching: Pattern | None = None,
    **tables: Count,
) -> _QueryAssertion:
    """Like assert_queries, and every query is on a listed table or matches
    a listed pattern. Give a table a (0, None) count to allow it without
    requiring it. ``matching`` narrows first: queries that don't match are
    ignored, not allowed or refused."""
    count = _count(exactly, at_least, at_most)
    return _QueryAssertion("assert_only_queries", targets, tables, count=count, only=True, matching=matching)


def assert_writes(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    matching: Pattern | None = None,
    **tables: Count,
) -> _QueryAssertion:
    """Like assert_queries, counting only inserts, updates and deletes. A table
    target counts only statements that write it."""
    count = _count(exactly, at_least, at_most)
    return _QueryAssertion("assert_writes", targets, tables, count=count, writes=True, matching=matching)


def assert_no_writes(*targets: Target, matching: Pattern | None = None) -> _QueryAssertion:
    """The block writes nothing, or nothing to any of the targets."""
    return _QueryAssertion("assert_no_writes", targets, negate=True, writes=True, matching=matching)


def assert_only_writes(
    *targets: Targets,
    exactly: int | None = None,
    at_least: int | None = None,
    at_most: int | None = None,
    matching: Pattern | None = None,
    **tables: Count,
) -> _QueryAssertion:
    """Like assert_writes, and every write is to a listed table or matches a
    listed pattern. Reads are ignored, those inside a write included. Give a
    table a (0, None) count to allow it without requiring it. ``matching``
    narrows first, as in assert_only_queries."""
    count = _count(exactly, at_least, at_most)
    return _QueryAssertion(
        "assert_only_writes", targets, tables, count=count, only=True, writes=True, matching=matching
    )


def assert_n_plus_one(
    *targets: Target,
    exclude: Target | Collection[Target] | None = None,
    matching: Pattern | None = None,
) -> _NPlusOneAssertion:
    """The block has an N+1, on any of the targets if given: the same read, two
    or more times from the same call stack. Pins a known N+1, so its fix gets
    noticed."""
    return _NPlusOneAssertion("assert_n_plus_one", targets, exclude=exclude, matching=matching, negate=False)


def assert_no_n_plus_one(
    *targets: Target,
    exclude: Target | Collection[Target] | None = None,
    matching: Pattern | None = None,
    writes: bool = False,
) -> _NPlusOneAssertion:
    """The block has no N+1, or none on any of the targets. ``exclude`` leaves
    out the ones touching a target, or a list of them, and ``matching`` narrows
    by SQL. ``writes=True`` also fails on a repeated write, for bulk code; a
    table target counts only the writes to it."""
    return _NPlusOneAssertion(
        "assert_no_n_plus_one", targets, exclude=exclude, matching=matching, negate=True, writes=writes
    )


# --- shared --------------------------------------------------------------


def _refuse_bare_decorator(name, targets):
    """@assert_no_writes passes the function as a target, and leaves an
    assertion that never runs in its place."""
    for target in targets:
        if column(target):  # a field's descriptor looks like a routine
            continue
        if inspect.isroutine(target) or isinstance(target, (classmethod, staticmethod)):
            raise TypeError(f"{name} decorates a function with parentheses: @{name}()")


def _counts(name, tables):
    """The table=count keywords. Refuses a misspelled option: as a table, a
    count of 0 would always pass."""
    for keyword, count in tables.items():
        option = difflib.get_close_matches(keyword, _OPTIONS, n=1, cutoff=0.8)
        if option:
            raise TypeError(
                f"{name} has no option {keyword!r}; did you mean {option[0]}=? "
                f"To count a table of that name, use a dict: {name}({{{keyword!r}: {count!r}}})"
            )
    return tables


def _key(target):
    """A regex stays a pattern, a field is a Column; anything else is a Table."""
    if is_pattern(target):
        return target
    return column(target) or table(target)


def _hit(query, key, writes=False) -> bool:
    if is_pattern(key):
        return key.search(query.sql_without_comments) is not None
    if isinstance(key, Column):
        return query._names(key)
    return query._touches(key, writes=writes)


def _literal(key) -> str:
    """A key as written in a call: 'users', User.name, re.compile('x')."""
    return repr(key)


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _count(exactly, at_least, at_most) -> tuple[int, int | None] | None:
    """The count arguments as (min, max); None if none is given."""
    given = {k: v for k, v in [("exactly", exactly), ("at_least", at_least), ("at_most", at_most)] if v is not None}
    for kwarg, value in given.items():
        if not _int(value):
            hint = "; for a range, combine at_least and at_most" if isinstance(value, (tuple, range)) else ""
            raise ValueError(f"{kwarg} must be a non-negative int, got {value!r}{hint}")
    if not given:
        return None
    if exactly is not None:
        others = ", ".join(f"{k}={v}" for k, v in given.items() if k != "exactly")
        if others:
            raise ValueError(f"exactly={exactly} can't be combined with {others}")
        return exactly, exactly
    if at_most is not None and (at_least or 0) > at_most:
        raise ValueError(f"at_least={at_least} is more than at_most={at_most}, so no count could satisfy both")
    return at_least or 0, at_most


def _bounds(value) -> tuple[int, int | None] | None:
    """A dict's count, an int or a (min, max) with None for no limit on either
    side, as (min, max); None if it isn't one."""
    if _int(value):
        return value, value
    if not (isinstance(value, tuple) and len(value) == 2 and all(b is None or _int(b) for b in value)):
        return None
    lo, hi = value[0] or 0, value[1]
    return (lo, hi) if hi is None or lo <= hi else None


class _Assertion(Block):
    names: list[str]  # the targets given as table names
    pattern: Pattern | None  # matching=

    def __enter__(self) -> Queries:
        check_names(self.names)
        capture = capture_queries()
        capture._owner = self
        self.queries = capture.__enter__()
        self._capture = capture
        return self.queries

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        closing = copy.copy(self)  # once closed, another thread may open self
        closing._capture.__exit__(exc_type, exc, tb)
        if exc_type is not None:
            return
        message = closing._check(closing.queries)
        if message:
            raise AssertionError(message)

    def _check(self, queries: Queries) -> str | None:
        raise NotImplementedError

    def _matching(self, queries: Queries) -> Queries:
        """Those that match the pattern. Refuses a str that matches none but
        nearly does, which would pass any assertion that expects none."""
        if self.pattern is None:
            return queries
        matched = queries.matching(self.pattern)
        if not matched and isinstance(self.pattern, str):
            found = near_miss(self.pattern, (q.sql_without_comments for q in queries))
            if found:
                raise ValueError(f"{self.pattern!r} matches no query as written, but one has {found!r}")
        return matched

    def _ignored(self) -> str:
        """What a count that came up short may be missing."""
        ignored = self._capture.ignored
        if not ignored:
            return ""
        (pattern, n), *rest = ignored.items()
        return ", ".join([f"{F.pluralize(n, 'query')} ignored by {pattern}", *(f"{n} by {p}" for p, n in rest)])


def _lines(*parts: str) -> str:
    return "\n".join(part for part in parts if part)


# --- query / only / writes -----------------------------------------------


class _QueryAssertion(_Assertion):
    def __init__(self, name, targets, tables=None, count=None, negate=False, only=False, writes=False, matching=None):
        _refuse_bare_decorator(name, targets)
        self.name = name
        self.negate = negate
        self.only = only
        self.writes = writes
        self.pattern = check_pattern(matching) if matching is not None else None
        self.expected = {}  # key => count
        self.total = None
        self.dict_given = False
        self.names = []

        for target in (*targets, _counts(name, tables)) if tables else targets:
            if isinstance(target, Mapping):
                if negate:
                    self._refuse_counts(target)
                self.dict_given = self.dict_given or bool(target)
                for t, wanted in target.items():
                    self._expect(t, self._validate_count(t, wanted))
            elif _int(target) and not negate:
                raise TypeError(
                    f"expected a table name or model, got {target!r}; to count queries, use exactly={target!r}"
                )
            else:
                self._expect(target, None)

        if only and not self.expected:
            forbid = (
                "assert_no_writes() to forbid every write" if writes else "assert_no_queries() to forbid every query"
            )
            raise ValueError(f"{name} needs at least one table or pattern; use {forbid}")

        if count is not None:
            self._set_count(count)

    # --- setup -------------------------------------------------------

    def _expect(self, target, count):
        if isinstance(target, str):
            self.names.append(target)
        key = _key(target)
        if isinstance(key, Column) and (self.only or self.writes):
            raise ValueError(f"{self.name} takes tables, not columns, got {key!r}; target {key.table!r}")
        for other in self.expected:
            if key == other if is_pattern(key) else key.overlaps(other):
                same = "" if repr(key) == repr(other) else f": {other!r} matches the same table"
                raise ValueError(f"{key!r} is listed more than once{same}")
        self.expected[key] = count

    def _refuse_counts(self, mapping):
        keys = [_literal(_key(t)) for t in mapping]
        counts = ", ".join(f"{key}: {count!r}" for key, count in zip(keys, mapping.values(), strict=True))
        raise ValueError(
            f"{self.name} takes no counts: use {self.name}({', '.join(keys)}), "
            f"or {self.name.replace('_no_', '_')}({{{counts}}}) to count"
        )

    def _validate_count(self, target, count):
        bounds = _bounds(count)
        if bounds:
            return bounds
        raise ValueError(
            f"count for {target!r} must be a non-negative int or a (min, max) tuple, max None for no limit, "
            f"got {count!r}"
        )

    def _set_count(self, count):
        if self.dict_given or len(self.expected) > 1:
            queries, total = ("writes", "assert_writes") if self.writes else ("queries", "assert_queries")
            hint = f"to count the block's {queries} in total, add {total}({_arguments(count)})"
            if not self.dict_given:
                each = count[0] if count[0] == count[1] else count
                example = ", ".join(f"{_literal(k)}: {each!r}" for k in self.expected)
                hint += f"; to count each target, use a dict: {self.name}({{{example}}})"
            raise ValueError(f"a count applies to one target; {hint}")
        if self.expected:
            self.expected[next(iter(self.expected))] = count
        else:
            self.total = count

    # --- checking ----------------------------------------------------

    def _check(self, queries):
        self.all = queries
        scope = queries.writes if self.writes else queries
        self.scope = self._matching(scope)
        return self._negative() if self.negate else self._positive()

    def _hits(self, key):
        return [q for q in self.scope if _hit(q, key, self.writes)]

    def _positive(self):
        if not self.expected:
            self.marked = list(self.scope)
            if _satisfied(self.total, len(self.scope)):
                return None
            return self._failure(too_few=_too_few(self.total, len(self.scope)))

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
        return self._failure(too_few=any(_too_few(self.expected[key], self.actual[key]) for key in self.failing))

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
        return f"{head}, but {observed}\n{self._listing(focus=True)}"

    def _listed(self, query) -> bool:
        """A query is listed if it matches a listed pattern, or touches only
        listed tables. With no tables, only a read (SELECT 1) is harmless;
        DDL and the unparsed are not."""
        if any(is_pattern(key) and key.search(query.sql_without_comments) for key in self.expected):
            return True
        tables = self._tables(query)
        if not tables:
            return query.is_read
        return all(self._listed_table(t, query.database) for t in tables)

    def _tables(self, query):
        return query.write_tables if self.writes else query.tables

    def _listed_table(self, name, database) -> bool:
        return any(
            isinstance(key, Table) and key.matches_database(database) and same_table(key.name, name)
            for key in self.expected
        )

    # --- messages ----------------------------------------------------

    def _failure(self, too_few):
        head = f"expected block to {self._verb()} {self._object('and')}"
        if not self.all:
            head += ", but no queries were made"
        elif self.only or len(self.expected) > 1:
            head += f"\n{self._summary()}"
        else:
            head += f", but {self._observed()}"
        if not too_few:
            return _lines(head, self._listing(focus=True))
        return _lines(head, self._ignored(), self._savepoints(), self._listing())

    def _savepoints(self) -> str:
        """Why a total carried over from assertNumQueries comes up short."""
        n = self._capture.savepoints
        if not n or self.total is None or self._narrowed():
            return ""
        return f"{F.pluralize(n, 'savepoint statement')} not counted"

    def _summary(self):
        lines = []
        for key, count in self.expected.items():
            if key in self.failing:
                elsewhere = self._elsewhere(key)
                status = f"expected {_phrase(count)}"
                status += f"; {elsewhere}" if elsewhere else ""
            else:
                status = "ok"
            lines.append(f"  {_label(key)}: {self.actual[key]} ({status})")

        databases = F.several_databases(self.all)
        unlisted = Counter()
        for q in self.unlisted:
            names = [t for t in self._tables(q) if not self._listed_table(t, q.database)] or ["(no tables)"]
            for name in names:
                unlisted[F.with_database(name, q, databases)] += 1
        lines += [f"  {name}: {n} (not listed)" for name, n in unlisted.items()]
        return "\n".join(lines)

    def _listing(self, focus=False):
        """focus: only the queries at fault. Not when a count came up short: the
        query that should have matched may be among the others."""
        return F.listing(self.all, marked=self.marked, focus=focus)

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
        if not isinstance(key, Table) or key.databases is None:
            return ""
        anywhere = Table(key.name)
        counts = Counter(
            q.database for q in self.scope if q._touches(anywhere, writes=self.writes) and not _hit(q, key, self.writes)
        )
        return ", ".join(f"{n} on {database}" for database, n in counts.items())

    def _narrowed(self):
        return self.writes or self.pattern is not None

    def _verb(self):
        return ("only " if self.only else "") + ("write to" if self.writes else "query")

    def _object(self, joiner):
        """What the block should query: "the database", or the targets, then
        the narrowing, then the count."""
        matching = f" matching {self.pattern!r}" if self.pattern is not None else ""
        counting = f", counting queries{matching}" if matching else ""
        if not self.expected:
            count = f" {_phrase(self.total)}" if self.total is not None else ""
            return f"the database{matching}{count}"
        if all(count is None for count in self.expected.values()):
            # "only 'users' matching 'x'" would read as allowing those
            return f"{F.sentence((repr(k) for k in self.expected), joiner)}{counting if self.only else matching}"
        if len(self.expected) == 1 and not self.only:
            key, count = next(iter(self.expected.items()))
            return f"{key!r}{matching} {_phrase(count)}"

        words = [f"{key!r} {_phrase(count)}" for key, count in self.expected.items()]
        return f"{F.sentence(words, joiner)}{counting}"


def _satisfied(count, actual) -> bool:
    _, hi = count or (1, None)
    return not _too_few(count, actual) and (hi is None or actual <= hi)


def _too_few(count, actual) -> bool:
    lo, _ = count or (1, None)
    return actual < lo


def _arguments(count) -> str:
    """A (min, max) count as written in a call."""
    lo, hi = count
    if lo == hi:
        return f"exactly={lo}"
    if hi is None:
        return f"at_least={lo}"
    return f"at_least={lo}, at_most={hi}" if lo else f"at_most={hi}"


def _label(key):
    """Summary label: tables bare, columns and patterns as written."""
    return key.name if isinstance(key, Table) else repr(key)


def _phrase(count) -> str:
    lo, hi = count or (1, None)
    if lo == hi:
        return f"exactly {F.pluralize(lo, 'time')}"
    if hi is None:
        return "any number of times" if lo == 0 else f"at least {F.pluralize(lo, 'time')}"
    if lo == 0:
        return f"at most {F.pluralize(hi, 'time')}"
    return f"between {lo} and {hi} times"


# --- N+1 -----------------------------------------------------------------


class _NPlusOneAssertion(_Assertion):
    def __init__(self, name, targets, exclude, matching, negate, writes=False):
        _refuse_bare_decorator(name, targets)
        self.name = name
        self.negate = negate
        self.writes = writes
        if exclude is None:
            exclude = ()
        elif not isinstance(exclude, (list, tuple, set, frozenset)):
            exclude = (exclude,)
        elif not exclude:
            raise ValueError("exclude needs at least one table, model or pattern")
        self.targets = [_key(t) for t in targets]
        self.exclude = [_key(t) for t in exclude]
        self.names = [t for t in (*targets, *exclude) if isinstance(t, str)]
        self.pattern = check_pattern(matching) if matching is not None else None

    def _check(self, queries):
        all_groups = queries.n_plus_ones + (queries.writes.n_plus_ones if self.writes else [])
        self._matching(queries)  # refuses a near miss
        groups = [g for g in all_groups if self._wanted(g)]

        if self.negate:
            if not groups:
                return None
            return f"expected block not to {self._description()}, but found {len(groups)}:\n{_groups(groups)}"

        if groups:
            return None
        head = f"expected block to {self._description()}"
        if not queries:
            return _lines(f"{head}, but no queries were made", self._ignored())
        if not all_groups:
            fixed = "The N+1 looks fixed: assert_no_n_plus_one would keep it that way"
            return _lines(f"{head}, but {self._no_repeats(queries)}", self._ignored(), fixed, F.listing(queries))
        return _lines(f"{head}, but found {len(all_groups)} elsewhere:", _groups(all_groups), self._ignored())

    def _wanted(self, group) -> bool:
        if self.targets and not self._touches(group, self.targets):
            return False
        if self.exclude and self._touches(group, self.exclude):
            return False
        return self.pattern is None or bool(group.matching(self.pattern))

    @staticmethod
    def _touches(group, keys) -> bool:
        return any(_hit(q, key, writes=q.is_write) for q in group for key in keys)

    def _description(self):
        desc = f"cause N+1 {'reads or writes' if self.writes else 'queries'}"
        if self.targets:
            desc += f" on {F.sentence((repr(k) for k in self.targets), 'or')}"
        if self.pattern is not None:
            desc += f" matching {self.pattern!r}"
        if self.exclude:
            desc += f" (excluding those on {F.sentence((repr(k) for k in self.exclude), 'or')})"
        return desc

    @staticmethod
    def _no_repeats(queries):
        """The listing shows repeats; say why they didn't count."""
        by_fingerprint = Counter(q.fingerprint for q in queries.reads)
        repeated = sum(n for n in by_fingerprint.values() if n > 1)
        if not repeated:
            return "no query repeated"
        return f"{repeated} identical queries came from different call stacks, databases or requests"


def _groups(groups):
    return "\n".join(F.group(g) for g in groups)
