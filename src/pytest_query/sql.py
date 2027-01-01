"""SQL analysis over one tokenizer, shared by sqlite, postgres and mysql.

Total: never raises; unknown input yields [] / "other".

A port of rspec-query's RSpec::Query::SQL. Django's ``%s`` and
``%(name)s`` placeholders are read as placeholders too.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

__all__ = ["columns", "fingerprint", "normalize", "operation", "strip_comments", "tables", "write_tables"]

OPERATIONS = {
    "SELECT": "select",
    "INSERT": "insert",
    "UPDATE": "update",
    "DELETE": "delete",
    "TRUNCATE": "delete",
    "TABLE": "select",  # postgres TABLE t
}

# Unquoted words that can't be a table name or alias.
KEYWORDS = frozenset(
    [
        "AND",
        "AS",
        "CROSS",
        "DEFAULT",
        "DELETE",
        "EXCEPT",
        "FETCH",
        "FOR",
        "FORCE",
        "FROM",
        "FULL",
        "GROUP",
        "HAVING",
        "IGNORE",
        "INNER",
        "INSERT",
        "INTERSECT",
        "INTO",
        "JOIN",
        "LATERAL",
        "LEFT",
        "LIMIT",
        "LOCK",
        "NATURAL",
        "NOT",
        "OF",
        "OFFSET",
        "ON",
        "OR",
        "ORDER",
        "OUTER",
        "PARTITION",
        "REFERENCES",
        "RETURNING",
        "RIGHT",
        "SELECT",
        "SET",
        "STRAIGHT_JOIN",
        "TABLE",
        "TABLESAMPLE",
        "UNION",
        "UPDATE",
        "USE",
        "USING",
        "VALUES",
        "WHEN",
        "WHERE",
        "WINDOW",
        "WITH",
    ]
)

LITERALS = ("string", "number", "placeholder")

# Words skipped before the name in a target, named or ref position, when a
# name or another of them follows.
SKIP = {
    "target": ("ONLY", "IGNORE", "LOW_PRIORITY", "TEMP", "TEMPORARY", "UNLOGGED", "TABLE"),
    "named": ("TABLE", "ONLY", "IF", "NOT", "EXISTS"),
    "ref": (),
}

# Words that make the bare word after them an alias or syntax, not a column:
# AS x, NULLS LAST, AT TIME ZONE, FOR NO KEY UPDATE.
NOT_BEFORE_COLUMN = ("AS", "NULLS", "AT", "TIME", "NO")

_WS = " \t\r\n\f\v"
_SPACE = re.compile(r"[ \t\r\n\f\v]+")
_LINE_COMMENT = re.compile(r"--[^\n]*")
_COMMENT_EDGE = re.compile(r"/\*|\*/")
_STRING_PREFIX = re.compile(r"[EeNnXxBb]?'")
_STRING_ESCAPES = re.compile(r"(?:[^'\\]|''|\\.)*", re.DOTALL)
_STRING_PLAIN = re.compile(r"(?:[^']|'')*", re.DOTALL)
_DOLLAR_TAG = re.compile(r"\$(?:[^\W\d]\w*)?\$")
_DOUBLE_QUOTED = re.compile(r'"((?:[^"]|"")*)("?)')
_BACKTICK = re.compile(r"`((?:[^`]|``)*)(`?)")
_BRACKET = re.compile(r"\[([^\W\d][^\]]*)\]")
_PLACEHOLDER = re.compile(r"\$[0-9]+|\?|:[^\W\d][A-Za-z0-9_]*|%s|%\([^)]*\)s")
_NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|[0-9]+(?:\.[0-9]*)?(?:[eE][-+]?[0-9]+)?|\.[0-9]+(?:[eE][-+]?[0-9]+)?")
_WORD = re.compile(r"[^\W\d][\w$]*")


@dataclass
class _Token:
    type: str
    value: str
    raw: str
    space: bool


@dataclass
class _Reading:
    tokens: list = field(default_factory=list)
    comments: list = field(default_factory=list)
    open_quote: bool = False
    open_comment: bool = False


def _upper_eq(a: str, b: str) -> bool:
    return a.upper() == b.upper()


def _word(token, *words) -> bool:
    return token is not None and token.type == "word" and any(_upper_eq(token.value, w) for w in words)


def _punct(token, char) -> bool:
    return token is not None and token.type == "punct" and token.value == char


def _name(token) -> bool:
    """A token that can name a table or alias."""
    if token is None:
        return False
    return token.type == "ident" or (token.type == "word" and token.value.upper() not in KEYWORDS)


def _at(seq, i):
    return seq[i] if 0 <= i < len(seq) else None


def _uniq(items):
    seen = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


# --- public API ----------------------------------------------------------


def tables(sql) -> list:
    """Table names, unique, in first-seen order. CTE names are left out."""
    return _walk(sql)[0]


def write_tables(sql) -> list:
    """The tables a statement writes: INSERT/MERGE INTO, UPDATE, DELETE and
    TRUNCATE targets, including writes inside CTEs. Tables only read in a
    subquery, join or USING are left out."""
    return _walk(sql)[1]


def columns(sql) -> list:
    """The columns a statement names, as unique (table, column) pairs, with
    "*" for every column of a table. Aliases are resolved. A column with no
    qualifier is paired with each table in scope: it could be any of theirs."""
    return _uniq(pair for reading in _readings(sql) for pair in _TableWalker(reading.tokens).columns())


def operation(sql) -> str:
    """ "select", "insert", "update", "delete", or "other"."""
    tokens = _lex(sql).tokens
    i = 0
    while i < len(tokens) and _punct(tokens[i], "("):
        i += 1
    tokens = tokens[i:]
    if not tokens:
        return "other"
    if not _word(tokens[0], "WITH"):
        return OPERATIONS.get(tokens[0].value.upper(), "other")

    # the statement after the CTE list
    depth = 0
    for t in tokens:
        if _punct(t, "("):
            depth += 1
        if _punct(t, ")"):
            depth -= 1
        if depth <= 0 and t.type == "word" and t.value.upper() in OPERATIONS:
            return OPERATIONS[t.value.upper()]
    return "other"


def fingerprint(sql) -> str:
    """Normalized SQL: literals and placeholders become ?, all-? lists (?),
    repeated VALUES rows one row, comments dropped, whitespace squished."""
    tokens = _lex(sql).tokens
    out = []  # [text, space before]
    open_ = []  # per open paren: [its index in out, only ? and , so far, has a ?]
    sign_space = None  # the space before a dropped minus sign

    for i, t in enumerate(tokens):
        if _sign(tokens, i):
            sign_space = t.space
            continue

        text = "?" if (t.type in LITERALS or _word(t, "TRUE", "FALSE")) else t.raw
        space = t.space if sign_space is None else sign_space
        sign_space = None

        if text == "(":
            open_.append([len(out), True, False])
            out.append([text, space])
            continue

        if text == ")" and open_:
            start, lst, value = open_.pop()
            if lst and value:
                text, space = "(?)", out[start][1]
                del out[start:]
        out.append([text, space])

        if not open_:
            continue
        parent = open_[-1]
        parent[1] = parent[1] and text in ("?", "(?)", ",")
        parent[2] = parent[2] or text == "?"

    parts = []
    for i, (text, space) in enumerate(_squash_values(out)):
        parts.append(f" {text}" if i > 0 and space else text)
    return "".join(parts)


def strip_comments(sql) -> str:
    """The SQL with comments removed and string literals left as they are.
    A comment is removed only when every reading sees it."""
    sql = normalize(sql)
    readings = _readings(sql)
    comments = readings[0].comments
    for reading in readings[1:]:
        others = set(reading.comments)
        comments = [c for c in comments if c in others]
    if not comments:
        return sql

    out = ""
    pos = 0
    for start, end in comments:
        out += sql[pos:start]
        pos = end
        # one gap where the comment was: keep words apart, don't double spaces
        if sql[pos : pos + 1] and sql[pos] in _WS:
            out = out.rstrip(" \t")
        elif not (out and out[-1] in _WS):
            out += " "
    return (out + sql[pos:]).strip(_WS + "\0")


# --- readings ------------------------------------------------------------


def _walk(sql):
    """A table any reading finds is reported."""
    found, written = [], []
    for reading in _readings(sql):
        f, w = _TableWalker(reading.tokens).call()
        found += f
        written += w
    return _uniq(found), _uniq(written)


def _readings(sql):
    """Whether backslashes escape quotes depends on the database: mysql yes,
    postgres and sqlite no. SQL with a backslash is read the default way
    (escapes after a backtick identifier) and with escapes throughout. A
    reading that leaves a quote open is dropped: no database runs that."""
    sql = normalize(sql)
    if "\\" not in sql:
        return [_lex(sql)]
    all_ = [_lex(sql, backslashes=b) for b in (None, True)]
    closed = [r for r in all_ if not r.open_quote]
    return closed or all_


def _lex(sql, backslashes=None):
    """Postgres nests block comments, sqlite and mysql don't: they nest
    unless nesting leaves a comment or quote open."""
    sql = normalize(sql)
    nested = _tokenize(sql, backslashes, nesting=True)
    if not (nested.open_comment or nested.open_quote):
        return nested
    return _tokenize(sql, backslashes, nesting=False)


def normalize(sql) -> str:
    """SQL as a str: bytes decoded as UTF-8, None as ""."""
    if sql is None:
        return ""
    if isinstance(sql, (bytes, bytearray)):
        return bytes(sql).decode("utf-8", errors="replace")
    return str(sql)


def _sign(tokens, i) -> bool:
    """A minus that touches the number or placeholder after it, and not the
    value before it, is that literal's sign."""
    t = tokens[i]
    nxt = _at(tokens, i + 1)
    if not (t.type == "punct" and t.value == "-" and nxt is not None and not nxt.space):
        return False
    if nxt.type not in ("number", "placeholder"):
        return False
    prev = tokens[i - 1] if i > 0 else None
    return t.space or prev is None or (prev.type == "punct" and prev.value not in (")", "]"))


def _squash_values(out):
    """VALUES (?), (?), (?) => VALUES (?)"""
    result = []
    i = 0
    n = len(out)
    while i < n:
        result.append(out[i])
        i += 1
        if not (_upper_eq(result[-1][0], "VALUES") and i < n and out[i][0] == "(?)"):
            continue
        result.append(out[i])
        i += 1
        while i + 1 < n and out[i][0] == "," and out[i + 1][0] == "(?)":
            i += 2
    return result


def _subscript(prev) -> bool:
    """[ after a value is a subscript or ARRAY[...], not a [name]."""
    if prev is None:
        return False
    if prev.type == "word":
        return prev.value.upper() not in KEYWORDS
    return prev.type != "punct" or prev.value in (")", "]")


def _tokenize(sql: str, backslashes, nesting: bool) -> _Reading:
    """backslashes: whether \\' escapes a quote. By default, once a backtick
    identifier appears. nesting: whether /* inside a block comment opens a
    nested one. Returns the tokens, the [start, end) range of each comment,
    and whether the SQL ended inside a quote or block comment."""
    reading = _Reading()
    tokens = reading.tokens
    space = False
    pos = 0
    n = len(sql)

    while pos < n:
        m = _SPACE.match(sql, pos)
        if m:
            pos = m.end()
            space = True
            continue

        start = pos
        m = _LINE_COMMENT.match(sql, pos)
        if m:
            pos = m.end()
            reading.comments.append((start, pos))
            space = True
            continue

        if sql.startswith("/*", pos):
            pos += 2
            depth = 1
            if nesting:
                while depth > 0:
                    m = _COMMENT_EDGE.search(sql, pos)
                    if not m:
                        break
                    pos = m.end()
                    depth += 1 if m.group() == "/*" else -1
            else:
                end = sql.find("*/", pos)
                if end >= 0:
                    pos = end + 2
                    depth = 0
            if depth != 0:
                reading.open_comment = True
                pos = n
            reading.comments.append((start, pos))
            space = True
            continue

        value = None
        m = _STRING_PREFIX.match(sql, pos)
        if m:
            prefix = m.group()
            pos = m.end()
            escapes = backslashes or prefix[0] in "Ee"
            pos = (_STRING_ESCAPES if escapes else _STRING_PLAIN).match(sql, pos).end()
            if sql.startswith("'", pos):
                pos += 1
            else:
                reading.open_quote = True
                pos = n
            type_ = "string"
        elif (m := _DOLLAR_TAG.match(sql, pos)) is not None:  # postgres $tag$...$tag$
            tag = m.group()
            end = sql.find(tag, m.end())
            if end >= 0:
                pos = end + len(tag)
            else:
                reading.open_quote = True
                pos = n
            type_ = "string"
        elif (m := _DOUBLE_QUOTED.match(sql, pos)) is not None:
            pos = m.end()
            if not m.group(2):
                reading.open_quote = True
            type_, value = "ident", m.group(1).replace('""', '"')
        elif (m := _BACKTICK.match(sql, pos)) is not None:
            pos = m.end()
            if not m.group(2):
                reading.open_quote = True
            if backslashes is None:
                backslashes = True
            type_, value = "ident", m.group(1).replace("``", "`")
        elif not _subscript(tokens[-1] if tokens else None) and (m := _BRACKET.match(sql, pos)) is not None:
            pos = m.end()
            type_, value = "ident", m.group(1)
        elif sql.startswith("::", pos):
            pos += 2
            type_ = "punct"
        elif (m := _PLACEHOLDER.match(sql, pos)) is not None:
            pos = m.end()
            type_ = "placeholder"
        elif (m := _NUMBER.match(sql, pos)) is not None:
            pos = m.end()
            type_ = "number"
        elif (m := _WORD.match(sql, pos)) is not None:
            pos = m.end()
            type_ = "word"
        else:
            pos += 1
            type_ = "punct"

        raw = sql[start:pos]
        tokens.append(_Token(type_, raw if value is None else value, raw, space))
        space = False

    return reading


# --- table walker --------------------------------------------------------


@dataclass
class _Frame:
    kind: str  # "query" (subquery or CTE body), "list" (parenthesized join) or "expr"
    resume: str | None = None
    cte: str | None = None
    id: int = field(default_factory=itertools.count(1).__next__)


class _TableWalker:
    """Walks the tokens with a paren stack. Each open paren is a query
    (subquery or CTE body, scanned normally), a list (a parenthesized join,
    scanned normally) or an expr (function args, lists; FROM inside is
    EXTRACT/TRIM/SUBSTRING syntax, not a table)."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.found = []
        self.seen = set()
        self.ctes = []  # [name, depth of its WITH]
        self.stack = []
        self.state = None
        self.recursive = False
        self.pending_cte = None
        # the write in progress: the frame depth it's at, and whether it
        # runs until SET (UPDATE) or until its table list ends
        self.write = None
        self.written = []
        self.delete_names = []  # mysql DELETE t1, t2 FROM ...: [table or alias, query level]
        self.assign = None  # mysql multi-table UPDATE's SET list
        self.aliases = {}  # (query level, alias) => table
        self.last = None
        # a scope is the ids of the queries open around a token, outermost first
        self.sources = {}  # scope => [(table name or alias, table)]
        self.references = []  # (scope, qualifier, column)

    def call(self):
        i = 0
        while i < len(self.tokens):
            i = self.step(i)
        self.finish_assign()
        written = self.written + [self.aliases.get((lvl, n.lower()), n) for n, lvl in self.delete_names]
        return self.found, _uniq(written)

    def columns(self):
        self.call()
        return [(table, column) for ref in self.references for table, column in self.resolve(*ref)]

    def resolve(self, scope, qualifier, column):
        """A subquery sees the tables of the queries around it, nearest first."""
        visible = [self.sources.get(scope[:n], []) for n in range(len(scope), -1, -1)]
        if qualifier is None:
            if column == "*":
                visible = visible[:1]
            return [(table, column) for sources in visible for _, table in sources]
        qualifier = qualifier.lower()
        for sources in visible:
            named = [table for name, table in sources if f".{name.lower()}".endswith(f".{qualifier}")]
            if named:
                return [(table, column) for table in named]
        return []  # a subquery's or CTE's: its own body names the real column

    def tok(self, i):
        return _at(self.tokens, i)

    def step(self, i):
        """Handles the token at i and returns the index of the next one."""
        tok = self.tokens[i]
        state = self.state

        if state in ("target", "named", "ref"):
            # A write target (never a CTE), a name after TABLE or an index's
            # ON, or after REFERENCES (a single name).
            if state == "target" and _word(tok, "OR"):  # sqlite UPDATE OR IGNORE
                return i + 2
            if state == "target" and _punct(tok, "("):  # mysql UPDATE (a JOIN b)
                return self.table_paren(i)

            skip = SKIP[state]
            if _word(tok, *skip) and (_name(self.tok(i + 1)) or _word(self.tok(i + 1), *skip)):
                return i + 1

            if _name(tok):
                name, j = self.read_name(i)
                self.record(name, cte=state != "target")
                self.state = None if state == "ref" else "after_table"
                return j
        elif state == "assign":
            # a SET target: t.col names t, a bare col could be any table
            if _name(tok):
                self.reference(i)
                name, j = self.read_name(i)
                if "." in name:
                    self.assign["qualifiers"].append(name.rpartition(".")[0])
                else:
                    self.assign["unqualified"] = True
                self.state = None
                return j
            self.assign["unqualified"] = True
        elif state == "index":
            # [UNIQUE] INDEX [CONCURRENTLY] [IF NOT EXISTS] [name] ON t
            if _word(tok, "ON"):
                return self.transition(i, "named")
            if _name(tok) or _word(tok, "NOT"):
                return i + 1
        elif state == "delete":
            if _word(tok, "LOW_PRIORITY", "QUICK", "IGNORE") or _punct(tok, ","):
                return i + 1

            if _word(tok, "FROM"):
                if not self.delete_names:
                    return self.transition(i, "target")
                self.write = None
                return self.transition(i, "table")

            if _name(tok):
                name, j = self.read_name(i)
                self.delete_names.append((name, self.level()))
                return j
        elif state == "table":
            if _word(tok, "LATERAL", "ONLY"):
                return i + 1
            if _word(tok, "ROWS") and _word(self.tok(i + 1), "FROM"):  # ROWS FROM (f(), g())
                return i + 2
            if _punct(tok, "("):
                return self.table_paren(i)

            if _name(tok):
                name, j = self.read_name(i)
                if _punct(self.tok(j), "("):  # function in FROM, e.g. generate_series(...)
                    self.stack.append(_Frame("expr", "after_table"))
                    self.state = None
                    return j + 1
                self.record(name)
                self.state = "after_table"
                return j
        elif state in ("after_table", "after_alias"):
            if state == "after_table" and _word(tok, "AS"):
                return self.transition(i, "alias")
            if state == "after_table" and _name(tok):  # bare alias
                return self.alias(i)
            if _punct(tok, ","):
                return self.transition(i, "table")
            if _punct(tok, "("):  # column list: INSERT INTO t (a, b) or AS v(a, b)
                self.stack.append(_Frame("expr", "after_table"))
                self.state = None
                return i + 1
        elif state == "alias":
            if _name(tok):
                return self.alias(i)
        elif state == "cte_name":
            if tok.type in ("ident", "word"):
                self.pending_cte = tok.value.lower()
                return self.transition(i, "cte_as")
        elif state == "cte_as":
            if _punct(tok, "("):  # column list
                self.stack.append(_Frame("expr", "cte_as"))
                self.state = None
                return i + 1
            if _word(tok, "AS"):
                return self.transition(i, "cte_body")
        elif state == "cte_body":
            if _word(tok, "NOT", "MATERIALIZED"):
                return i + 1
            if _punct(tok, "("):
                if self.recursive:
                    self.ctes.append((self.pending_cte, len(self.stack)))
                self.stack.append(_Frame("query", "cte_next", self.pending_cte))
                self.state = None
                return i + 1
        elif state == "cte_next":  # noqa: SIM102 - one branch per state, like its siblings
            if _punct(tok, ","):
                return self.transition(i, "cte_name")

        self.state = None
        if self.write and not self.write["until_set"]:  # its table list ended
            self.write = None
        return self.scan(i)

    def scan(self, i):
        tok = self.tokens[i]
        nxt = self.tok(i + 1)
        top = self.stack[-1] if self.stack else None
        self.reference(i)

        if _punct(tok, "("):
            kind = "query" if _word(nxt, "SELECT", "WITH") else "expr"
            self.stack.append(_Frame(kind))
        elif _punct(tok, ")"):
            frame = self.stack.pop() if self.stack else None
            if frame is not None and frame.cte:
                self.ctes.append((frame.cte, len(self.stack)))
            self.ctes = [c for c in self.ctes if c[1] <= len(self.stack)]  # out of their WITH's scope
            self.state = frame.resume if frame is not None else None
            if frame is not None and frame.kind != "list":
                self.last = None  # an alias here names a subquery or function, not a table
            if self.assign and len(self.stack) < self.assign["depth"]:
                self.finish_assign()
        elif _punct(tok, ";"):
            self.ctes = [c for c in self.ctes if c[1] < len(self.stack)]
            self.finish_assign()
        elif self.assign and self.assign["depth"] == len(self.stack) and _punct(tok, ","):
            self.state = "assign"
        elif (
            self.assign
            and self.assign["depth"] == len(self.stack)
            and _word(tok, "WHERE", "FROM", "ORDER", "LIMIT", "RETURNING")
        ):
            self.finish_assign()
        elif _word(tok, "REFERENCES"):  # also in CREATE TABLE's column list
            self.state = "ref"
        elif top is not None and top.kind == "expr":
            pass  # no tables in expressions, only in their subqueries
        elif _word(tok, "WITH"):
            self.recursive = _word(nxt, "RECURSIVE")
            self.state = "cte_name"
            if self.recursive:
                return i + 2
        elif _word(tok, "FROM"):
            if not self.distinct_from(i):
                self.state = "table"
        elif _word(tok, "INTO"):
            self.start_write("target")
        elif _word(tok, "JOIN", "STRAIGHT_JOIN"):
            self.state = "table"
        elif _word(tok, "UPDATE"):
            # not FOR UPDATE, DO UPDATE, ON DUPLICATE KEY UPDATE, ON UPDATE CASCADE
            if not self.after(i, "FOR", "DO", "KEY", "ON"):
                self.start_write("target", until_set=True)
        elif _word(tok, "DELETE"):
            if not self.after(i, "ON"):
                self.start_write("delete")
        elif _word(tok, "TRUNCATE"):
            self.start_write("named")
        elif _word(tok, "TABLE"):
            self.state = "named"
        elif _word(tok, "INDEX"):
            self.state = "index"
        elif _word(tok, "TO"):
            if self.after(i, "RENAME"):
                self.state = "ref"
        elif _word(tok, "SET"):
            if self.write and self.write["depth"] == len(self.stack):
                self.set_clause()
        elif _word(tok, "USING"):  # noqa: SIM102 - one branch per keyword, like its siblings
            # DELETE ... USING t, not JOIN ... USING (col)
            if not _punct(nxt, "("):
                self.state = "table"

        return i + 1

    def table_paren(self, i):
        """A subquery, or a parenthesized join scanned as a table list."""
        subquery = _word(self.tok(i + 1), "SELECT", "WITH", "VALUES")
        self.stack.append(_Frame("query" if subquery else "list", "after_table"))
        self.state = None if subquery else "table"
        return i + 1

    def start_write(self, state, until_set=False):
        self.state = state
        self.write = {"depth": len(self.stack), "until_set": until_set, "from": len(self.written)}

    def set_clause(self):
        """Ends the write. An UPDATE of several tables (mysql) writes the ones
        its SET list names, so hold them back until that list is read."""
        tables_ = self.written[self.write["from"] :]
        if self.write["until_set"] and len(tables_) > 1:
            del self.written[self.write["from"] :]
            self.assign = {
                "depth": len(self.stack),
                "level": self.level(),
                "tables": tables_,
                "qualifiers": [],
                "unqualified": False,
            }
            self.state = "assign"
        self.write = None

    def finish_assign(self):
        if not self.assign:
            return
        tables_ = self.assign["tables"]
        named = [self.aliases.get((self.assign["level"], q.lower()), q) for q in self.assign["qualifiers"]]
        known = all(any(_upper_eq(t, q) for t in tables_) for q in named)
        narrow = known and named and not self.assign["unqualified"]
        if narrow:
            self.written += [t for t in tables_ if any(_upper_eq(q, t) for q in named)]
        else:
            self.written += tables_
        self.assign = None

    def after(self, i, *words):
        return i > 0 and _word(self.tokens[i - 1], *words)

    def alias(self, i):
        """AS x or a bare x after a table."""
        if self.last:
            self.aliases.setdefault((self.level(), self.tokens[i].value.lower()), self.last)
            self.sources.setdefault(self.scope(), []).append((self.tokens[i].value, self.last))
        return self.transition(i, "after_alias")

    def level(self):
        """Subqueries open; an alias names its table only at its own level."""
        return sum(1 for f in self.stack if f.kind == "query")

    def scope(self):
        return tuple(f.id for f in self.stack if f.kind == "query")

    def reference(self, i):
        """Notes the column named at i, if one is. Table names and aliases are
        read before this sees them."""
        tok, prev = self.tokens[i], self.tok(i - 1)
        if _punct(prev, "."):  # the rest of a name already read
            return
        if _punct(tok, "*"):  # not COUNT(*) or a * b
            nxt = self.tok(i + 1)
            ends = nxt is None or _word(nxt, "FROM") or any(_punct(nxt, c) for c in ",);")
            if ends and not _punct(prev, "("):
                self.references.append((self.scope(), None, "*"))
            return
        if not _name(tok) or _word(prev, *NOT_BEFORE_COLUMN) or _punct(prev, "::"):
            return
        name, j = self.read_name(i)
        if _punct(self.tok(j), "("):  # a function
            return
        if _punct(self.tok(j), ".") and _punct(self.tok(j + 1), "*"):
            qualifier, column = name, "*"
        else:
            qualifier, _, column = name.rpartition(".")
        self.references.append((self.scope(), qualifier or None, column))

    def transition(self, i, state):
        self.state = state
        return i + 1

    def distinct_from(self, i):
        """IS [NOT] DISTINCT FROM"""
        return i >= 2 and _word(self.tokens[i - 1], "DISTINCT") and _word(self.tokens[i - 2], "IS", "NOT")

    def read_name(self, i):
        """schema.table, as written."""
        name = self.tokens[i].value
        j = i + 1
        while _punct(self.tok(j), ".") and self.tok(j + 1) is not None and self.tok(j + 1).type in ("ident", "word"):
            name = f"{name}.{self.tokens[j + 1].value}"
            j += 2
        return name, j

    def record(self, name, cte=True):
        """cte: False for a write target, which is always a real table."""
        if not name:
            return
        if cte and "." not in name and any(c[0] == name.lower() for c in self.ctes):
            self.last = None
            return

        self.last = name
        self.sources.setdefault(self.scope(), []).append((name, name))
        if name not in self.seen:
            self.seen.add(name)
            self.found.append(name)
        if self.write and all(f.kind == "list" for f in self.stack[self.write["depth"] :]):
            self.written.append(name)
