"""The queries a block made."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import overload

from .errors import hide_own_errors
from .query import Query
from .targets import Pattern, TableTarget, checked_table, matcher

__tracebackhide__ = hide_own_errors

__all__ = ["Queries"]


class Queries(Sequence[Query]):
    """The queries a block made. Narrowing methods return Queries, so they
    chain. After ``writes``, ``tables`` and ``touching`` mean the tables
    written, and ``n_plus_ones`` the repeated writes."""

    _queries: Sequence[Query]

    def __init__(self, queries: Iterable[Query] = (), *, writes: bool = False):
        self._queries = tuple(queries)
        self._writes = writes

    @overload
    def __getitem__(self, index: int) -> Query: ...
    @overload
    def __getitem__(self, index: slice) -> Queries: ...
    def __getitem__(self, index: int | slice) -> Query | Queries:
        if isinstance(index, slice):
            return self._narrow(self._queries[index])
        return self._queries[index]

    def __iter__(self) -> Iterator[Query]:
        return iter(self._queries)

    def __len__(self) -> int:
        return len(self._queries)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Queries):
            return list(self._queries) == list(other._queries)
        if isinstance(other, (list, tuple)):
            return list(self._queries) == list(other)
        return NotImplemented

    @property
    def tables(self) -> list[str]:
        """Every table the queries name (or write, after ``writes``), unique,
        in first-seen order."""
        return list(dict.fromkeys(t for q in self._queries for t in (q.write_tables if self._writes else q.tables)))

    @property
    def fingerprints(self) -> list[str]:
        """Each query's SQL with values replaced by ?, in order: the same from
        run to run, for a snapshot."""
        return [q.fingerprint for q in self._queries]

    @property
    def reads(self) -> Queries:
        return Queries([q for q in self._queries if q.is_read])

    @property
    def writes(self) -> Queries:
        return Queries([q for q in self._queries if q.is_write], writes=True)

    def touching(self, target: TableTarget) -> Queries:
        """Queries on a table name or model."""
        t = checked_table(target)
        return self._narrow(q for q in self._queries if q._touches(t, writes=self._writes))

    def matching(self, pattern: Pattern) -> Queries:
        """A compiled regex (searched), or a str matched as a substring of the
        SQL, comments aside."""
        matches = matcher(pattern)
        return self._narrow(q for q in self._queries if matches(q.sql_without_comments))

    @property
    def n_plus_ones(self) -> list[Queries]:
        """One Queries per N+1: identical reads from one call stack, asked
        for by one line (yours or a library's), on one database, two or more
        times, within one request or task when made in one. After ``writes``,
        the same for writes."""
        groups: dict[tuple[object, ...], list[Query]] = {}
        for q in self if self._writes else self.reads:
            groups.setdefault((q.fingerprint, q._call_stack, q._issuer, q.database, q._run), []).append(q)
        return [self._narrow(group) for group in groups.values() if len(group) > 1]

    def __repr__(self) -> str:
        from .formatter import listing

        head = f"<Queries size={len(self)}>"
        return f"{head}\n{listing(self)}" if self._queries else head

    def _narrow(self, queries: Iterable[Query]) -> Queries:
        return Queries(queries, writes=self._writes)
