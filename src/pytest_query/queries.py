"""The queries a block made."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .query import table

__all__ = ["Queries"]


class Queries(Sequence):
    """The queries a block made. Narrowing methods return Queries, so they
    chain. After ``writes``, ``tables`` and ``touching`` mean the tables
    written."""

    def __init__(self, queries=(), writes: bool = False):
        self._queries = tuple(queries)
        self._writes = writes

    def __getitem__(self, index):
        if isinstance(index, slice):
            return self._narrow(self._queries[index])
        return self._queries[index]

    def __len__(self):
        return len(self._queries)

    def __eq__(self, other):
        if isinstance(other, Queries):
            return self._queries == other._queries
        if isinstance(other, (list, tuple)):
            return list(self._queries) == list(other)
        return NotImplemented

    __hash__ = None

    @property
    def tables(self) -> list:
        """Every table the queries name (or write, after ``writes``), unique,
        in first-seen order."""
        names = []
        for q in self._queries:
            for t in q.write_tables if self._writes else q.tables:
                if t not in names:
                    names.append(t)
        return names

    @property
    def reads(self) -> Queries:
        return Queries([q for q in self._queries if q.is_read])

    @property
    def writes(self) -> Queries:
        return Queries([q for q in self._queries if q.is_write], writes=True)

    @property
    def fingerprints(self) -> list:
        """Each query's normalized SQL, in order. Handy for snapshot tools."""
        return [q.fingerprint for q in self._queries]

    def touching(self, target) -> Queries:
        """Queries on a table name or model."""
        t = table(target)
        return self._narrow(q for q in self._queries if q.touches(t, writes=self._writes))

    def matching(self, pattern) -> Queries:
        """A compiled regex (searched), or a str matched as a substring of the
        SQL, comments aside."""
        matches = _matcher(pattern)
        return self._narrow(q for q in self._queries if matches(q.sql_without_comments))

    def filter(self, predicate) -> Queries:
        return self._narrow(q for q in self._queries if predicate(q))

    def exclude(self, predicate) -> Queries:
        return self._narrow(q for q in self._queries if not predicate(q))

    def n_plus_ones(self) -> list:
        """One Queries per N+1: identical reads from one call stack on one
        database, two or more times, within one request or task when made in
        one."""
        groups = {}
        for q in self.reads:
            groups.setdefault((q.fingerprint, q.call_stack, q.database, q.run), []).append(q)
        return [Queries(group) for group in groups.values() if len(group) > 1]

    def __repr__(self):
        from .formatter import listing

        head = f"<Queries size={len(self)}>"
        return f"{head}\n{listing(self)}" if self._queries else head

    def _narrow(self, queries) -> Queries:
        return Queries(queries, writes=self._writes)


def _matcher(pattern):
    if isinstance(pattern, re.Pattern):
        return lambda sql: pattern.search(sql) is not None
    if isinstance(pattern, str):
        return lambda sql: pattern in sql
    raise TypeError(f"expected a compiled regex or str, got {pattern!r}")


def check_pattern(pattern):
    """Raises now on a bad pattern, not when the block runs."""
    _matcher(pattern)
    return pattern
