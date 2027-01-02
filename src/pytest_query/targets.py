"""What an assertion's targets and patterns mean, and the ones it refuses."""

from __future__ import annotations

import difflib
import itertools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeAlias

from . import sql as SQL
from .errors import hide_own_errors

if TYPE_CHECKING:
    from django.db.models import Field
    from django.db.models.query_utils import DeferredAttribute
    from sqlalchemy import FromClause

__all__ = [
    "Column",
    "Pattern",
    "Table",
    "TableTarget",
    "Target",
    "check_names",
    "check_pattern",
    "checked_table",
    "column",
    "is_pattern",
    "matcher",
    "near_miss",
    "same_table",
    "table",
]

__tracebackhide__ = hide_own_errors

#: A pattern over the SQL: a compiled regex is searched, a str is a substring.
Pattern: TypeAlias = "str | re.Pattern[str]"
#: A table name, a Django or SQLAlchemy model, or a SQLAlchemy Table
#: (typed as FromClause, as ``Model.__table__`` is).
TableTarget: TypeAlias = "str | type | FromClause | Table"
#: A Django model's field, as ``User.name`` or ``User._meta.get_field("name")``.
ColumnTarget: TypeAlias = "DeferredAttribute | Field[Any, Any]"
#: A table or column target, or a compiled regex searched in the SQL.
Target: TypeAlias = "TableTarget | ColumnTarget | re.Pattern[str]"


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
            and same_table(self.name, other.name)
            and (self.databases is None or other.databases is None or bool(self.databases & other.databases))
        )


@dataclass(frozen=True)
class Column:
    """What a column target matches: a column of a table."""

    table: Table
    name: str
    label: str  # as written in a call: User.name

    def __repr__(self) -> str:
        return self.label

    def overlaps(self, other: object) -> bool:
        """Whether both are the same column."""
        return isinstance(other, Column) and self.name == other.name and self.table.overlaps(other.table)


# in a str target, these mean SQL, which would never match a table name
_SQL_IN_A_NAME = re.compile(r"[\s(*]")
_STATEMENTS = SQL.OPERATIONS.keys() | {"ALTER", "CREATE", "DROP", "MERGE", "PRAGMA", "REPLACE", "WITH"}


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
    hint = f"; to match SQL, use matching({target!r})" if is_pattern(target) else ""
    raise TypeError(f"expected a table name or model, got {target!r}{hint}")


def column(target) -> Column | None:
    """A Column, from a model's field; None for any other target."""
    from .backends import model_column

    return model_column(target)


def is_pattern(target) -> bool:
    return isinstance(target, re.Pattern)


def check_names(names: Iterable[str]) -> None:
    """Refuses a name that can't be the table it means, which would pass any
    count that allows zero: a statement keyword, a model's name, or a near miss
    of a model's table. Any other name may be a raw table. Run it once the
    models are loaded: when a block opens, not when a decorator is built."""
    if not names:
        return
    from . import backends

    known = backends.known_tables()
    for name in names:
        if any(same_table(name, k) for k in known):
            continue
        keyword = name.upper()
        if keyword in _STATEMENTS:
            raise ValueError(f"{name!r} is a SQL keyword; to match SQL, use a compiled regex: {_whole_word(keyword)}")
        models = backends.models_named(name)
        if models:
            tables = " or ".join(sorted({repr(table(model)) for model in models}))
            raise ValueError(
                f"{name!r} names a model, not a table; target the model, {models[0].__name__}, or its table, {tables}"
            )
        guess = _guess(name, known)
        if guess:
            raise ValueError(
                f"{name!r} names no model's table; did you mean {guess!r}? "
                f"To target it anyway, use a compiled regex: {_whole_word(name)}"
            )


def checked_table(target: TableTarget) -> Table:
    """The Table to match now, its name checked."""
    found = table(target)
    if isinstance(target, str):
        check_names([target])
    return found


def _whole_word(name: str) -> str:
    name = re.sub(r"^\W+|\W+$", "", name)  # quotes: \b can't match beside one
    return rf"re.compile(r'\b{re.escape(name)}\b')"


def _guess(name: str, known: Iterable[str]) -> str | None:
    """The bare table name that name most likely misspells. A schema-qualified
    name is never a guess: other schemas aren't models."""
    if "." in name:
        return None
    close = difflib.get_close_matches(name.lower(), {k.rsplit(".", 1)[-1].lower() for k in known}, n=1)
    return close[0] if close else None


def matcher(pattern: Pattern) -> Callable[[str], bool]:
    if isinstance(pattern, re.Pattern):
        return lambda sql: pattern.search(sql) is not None
    if isinstance(pattern, str):
        return lambda sql: pattern in sql
    raise TypeError(f"expected a str or compiled regex, got {pattern!r}")


_QUOTES_OR_SPACE = r"""[\s"`]"""
_WORD = re.compile(r"\w")
_CAPITALS = re.compile(r"\b[A-Z]{5,}\b")  # shorter keywords are too alike: LIKE, ILIKE


def near_miss(pattern: str, sqls: Iterable[str]) -> str | None:
    """The first text in the SQL that pattern would match if case, identifier
    quotes and spacing didn't count, or if its keywords were spelled right.
    Whole words only: INSERT isn't a near miss of inserted_at."""
    tokens = re.findall(r"""\w+|[^\w\s"`]""", pattern)
    if not tokens:
        return None
    sqls = list(sqls)
    found = _loosely(tokens, sqls)
    if found:
        return found
    keywords = {word for sql in sqls for word in _CAPITALS.findall(sql)}
    spelled = [_keyword(token, keywords) for token in tokens]
    return _loosely(spelled, sqls) if spelled != tokens else None


def _keyword(token: str, keywords: Iterable[str]) -> str:
    """The keyword that token misspells, or token. Only words in capitals: two
    names can be a letter apart (post_id, host_id), and keywords rarely are."""
    if token in _STATEMENTS or not _CAPITALS.fullmatch(token):
        return token
    return next(iter(difflib.get_close_matches(token, keywords, n=1, cutoff=0.8)), token)


def _loosely(tokens: list[str], sqls: Iterable[str]) -> str | None:
    loose = re.escape(tokens[0])
    for before, after in itertools.pairwise(tokens):
        words = _WORD.match(before) and _WORD.match(after)
        loose += _QUOTES_OR_SPACE + ("+" if words else "*") + re.escape(after)
    start = r"(?<!\w)" if _WORD.match(tokens[0]) else ""
    end = r"(?!\w)" if _WORD.match(tokens[-1]) else ""
    found = re.compile(rf"""{start}["`]?{loose}["`]?{end}""", re.IGNORECASE)
    return next((m.group() for m in map(found.search, sqls) if m), None)


def check_pattern(pattern: Pattern) -> Pattern:
    """Raises now on a bad pattern, not when the block runs."""
    matcher(pattern)
    text = pattern.pattern if isinstance(pattern, re.Pattern) else pattern
    if not text.strip():
        raise ValueError("an empty pattern matches every query")
    return pattern
