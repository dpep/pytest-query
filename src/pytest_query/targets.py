"""What an assertion's targets and patterns mean, and the ones it refuses."""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeAlias

from .errors import hide_own_errors

if TYPE_CHECKING:
    from sqlalchemy import FromClause

__all__ = [
    "Pattern",
    "Table",
    "TableTarget",
    "Target",
    "check_names",
    "check_pattern",
    "is_pattern",
    "matcher",
    "same_table",
    "table",
]

__tracebackhide__ = hide_own_errors

#: A pattern over the SQL: a compiled regex is searched, a str is a substring.
Pattern: TypeAlias = "str | re.Pattern[str]"
#: A table name, a Django or SQLAlchemy model, or a SQLAlchemy Table
#: (typed as FromClause, as ``Model.__table__`` is).
TableTarget: TypeAlias = "str | type | FromClause | Table"
#: A table target, or a compiled regex searched in the SQL.
Target: TypeAlias = "TableTarget | re.Pattern[str]"


@dataclass(frozen=True)
class Table:
    """What a table target matches: a table name and, for a Django model, the
    databases the router sends it to. None databases: any database."""

    name: str
    databases: frozenset[str] | None = None

    def __repr__(self) -> str:
        return repr(self.name)

    def __str__(self) -> str:
        return self.name

    def matches_database(self, database: str | None) -> bool:
        """A query with no recorded database could be on any."""
        return self.databases is None or database is None or database in self.databases

    def overlaps(self, other: object) -> bool:
        """Whether one query could match both."""
        return (
            isinstance(other, Table)
            and self.name == other.name
            and (self.databases is None or other.databases is None or self.databases == other.databases)
        )


# in a str target, these mean SQL, which would never match a table name
_SQL_IN_A_NAME = re.compile(r"[\s(*]")


def same_table(a: str, b: str) -> bool:
    """Equal, or one side schema-qualified and its last segment the other's
    bare name. Two different schemas never match. Case is ignored, as SQL
    does for unquoted names."""
    a, b = a.lower(), b.lower()
    if a == b:
        return True
    if ("." in a) == ("." in b):
        return False
    qualified, bare = (a, b) if "." in a else (b, a)
    return qualified.split(".")[-1] == bare


def table(target: TableTarget) -> Table:
    """A Table, from a table name, a Django model, a SQLAlchemy model or
    Table, or a Table."""
    if isinstance(target, Table):
        return target
    if isinstance(target, str):
        if _SQL_IN_A_NAME.search(target):
            raise ValueError(
                f"{target!r} can't be a table name; to match SQL, use a compiled regex: "
                f"re.compile(r'{re.escape(target)}')"
            )
        if target:
            return Table(target)
    else:
        # deferred: the backends import this module
        from .backends import model_table

        resolved = model_table(target)
        if resolved:
            return resolved
    raise TypeError(f"expected a table name or model, got {target!r}")


def is_pattern(target) -> bool:
    return isinstance(target, re.Pattern)


def check_names(names):
    """A table name close to a model's table, but not one, is a typo, which
    would pass any count that allows zero. A schema-qualified name, or one
    close to no model's table, passes: raw tables and other schemas aren't
    models."""
    if not names:
        return
    from .backends import known_tables

    known = known_tables()
    for name in names:
        guess = "." not in name and _guess(name, known)
        if guess:
            pattern = rf"\b{re.escape(name)}\b"
            raise ValueError(
                f"{name!r} names no model's table; did you mean {guess!r}? "
                f"To target it anyway, use a compiled regex: re.compile(r'{pattern}')"
            )


def _guess(name, known) -> str | None:
    """The known table's bare name that name most likely misspells; None if
    name is known or close to none."""
    if any(same_table(name, k) for k in known):
        return None
    close = difflib.get_close_matches(name.lower(), {k.rsplit(".", 1)[-1].lower() for k in known}, n=1)
    return close[0] if close else None


def matcher(pattern: Pattern) -> Callable[[str], bool]:
    if isinstance(pattern, re.Pattern):
        return lambda sql: pattern.search(sql) is not None
    if isinstance(pattern, str):
        return lambda sql: pattern in sql
    raise TypeError(f"expected a compiled regex or str, got {pattern!r}")


def check_pattern(pattern: Pattern) -> Pattern:
    """Raises now on a bad pattern, not when the block runs."""
    matcher(pattern)
    return pattern
