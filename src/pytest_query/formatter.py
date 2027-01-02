"""Renders captured queries for failure messages and Queries' repr."""

from __future__ import annotations

import re
import threading

__all__ = ["group", "line", "listing", "pluralize", "sentence"]


#: How many -v pytest was given, less its -q; None when pytest isn't running.
verbosity: int | None = None
_LIST_ALL = 2  # -vv


def listing(queries, marked=(), focus=False) -> str:
    """One entry per query; marked ones (the cause of a failure) get a *.
    focus: list only those, and count the rest, unless pytest runs with -vv.

    * SELECT "users".* FROM "users" WHERE "users"."id" = %s  [1]  (users)
        from app/models.py:12 in load
    """
    databases = several_databases(queries)
    me = threading.get_ident()
    focus = focus and verbosity is not None and verbosity < _LIST_ALL
    entries = []
    others = 0
    for q in queries:
        at_fault = any(q is m for m in marked)
        if focus and not at_fault:
            others += 1
            continue
        marker = "*" if at_fault else "-"
        entries.append(entry(f"  {marker} {line(q, databases=databases, me=me)}", q.stack[:1]))
    if others:
        more = "v" * (_LIST_ALL - verbosity)
        entries.append(
            f"  ... and {pluralize(others, 'other query')} (add -{more} to list {'it' if others == 1 else 'them'})"
        )
    return "\n".join(entries)


def several_databases(queries) -> bool:
    """Databases are named only in a project with more than one."""
    from .backends import several_databases as configured_several

    configured = configured_several()
    if configured is not None:
        return configured
    return len({q.database for q in queries if q.database is not None}) > 1


def with_database(text, query, databases) -> str:
    """ "audits @replica" when databases are named."""
    return f"{text} @{query.database}" if databases and query.database else text


def group(queries) -> str:
    """An N+1 group: its size, the shared fingerprint and the full call site,
    from the library line that asked for it, if one did."""
    first = queries[0]
    frames = first._call_stack
    if first._issuer and first._issuer not in frames:
        frames = (first._issuer, *frames)
    return entry(f"  {len(queries)}x {first.fingerprint}", frames)


def line(query, databases=False, me=None) -> str:
    parts = [squish(query.sql)]
    params = _params(query)
    if params:
        parts.append(params)
    tables = ", ".join(query.tables) if query.tables else "no tables"
    parts.append(f"({with_database(tables, query, databases)})")
    if me is not None and query.thread != me:
        parts.append("(other thread)")
    return "  ".join(parts)


def _params(query) -> str:
    params = query.params
    if params is None or (hasattr(params, "__len__") and len(params) == 0):
        return ""
    if query._many:
        return f"[{pluralize(len(params), 'row')}]"
    if isinstance(params, dict):
        return repr({k: _plain(v) for k, v in params.items()})
    if isinstance(params, (list, tuple)):
        return repr([_plain(v) for v in params])
    return repr(params)


def _plain(param):
    """A psycopg number wrapper (Int4(10)) as the number it wraps."""
    if type(param).__module__.startswith("psycopg."):
        if isinstance(param, int) and not isinstance(param, bool):
            return int(param)
        if isinstance(param, float):
            return float(param)
    return param


# Spans shown as written: string literals (a backslash escapes, as mysql
# reads them), quoted identifiers, postgres $tag$ strings, block comments,
# and a line comment with the newline that ends it.
_VERBATIM = re.compile(
    r"""'(?:[^'\\]|''|\\.)*'?
    | "(?:[^"]|"")*"?
    | `(?:[^`]|``)*`?
    | (\$(?:[^\W\d]\w*)?\$)[\s\S]*?(?:\1|\Z)
    | /\*[\s\S]*?(?:\*/|\Z)
    | --[^\n]*\n?""",
    re.VERBOSE,
)
_SPACE = re.compile(r"\s+")


def squish(sql) -> str:
    """The SQL on one line, for display: each run of whitespace outside
    literals and quoted names becomes one space."""
    out = []
    pos = 0
    for m in _VERBATIM.finditer(sql):
        out += [_SPACE.sub(" ", sql[pos : m.start()]), m.group()]
        pos = m.end()
    out.append(_SPACE.sub(" ", sql[pos:]))
    return "".join(out).strip()


def entry(head, frames) -> str:
    if not frames:
        return head
    first, *rest = frames
    return "\n".join([head, f"      from {first}", *(f"           {frame}" for frame in rest)])


def pluralize(count, noun) -> str:
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {noun[:-1] + 'ies' if noun.endswith('y') else noun + 's'}"


def sentence(words, joiner) -> str:
    words = list(words)
    if len(words) < 2:
        return "".join(words)
    return f"{', '.join(words[:-1])} {joiner} {words[-1]}"
