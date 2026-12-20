"""The SQL tokenizer. ruby_sql_corpus.json is rspec-query's own SQL module run
over every string its spec passes it, plus fuzzed SQL, so the port and the
gem read SQL the same way. Regenerate with tests/tools/dump_ruby_corpus.rb."""

import json
import pathlib
import random

import pytest

from pytest_query import sql

CORPUS = json.loads((pathlib.Path(__file__).parent / "data" / "ruby_sql_corpus.json").read_text())["cases"]
FIELDS = ["tables", "write_tables", "operation", "fingerprint", "strip_comments"]


@pytest.mark.parametrize("case", CORPUS, ids=lambda c: c["sql"][:60])
def test_matches_rspec_query(case):
    got = {f: getattr(sql, f)(case["sql"]) for f in FIELDS}
    assert got == {f: case[f] for f in FIELDS}


@pytest.mark.parametrize(
    "statement, tables, operation",
    [
        # Django on sqlite and postgres: %s placeholders
        ('SELECT "users"."id", "users"."name" FROM "users" WHERE "users"."id" = %s LIMIT 21', ["users"], "select"),
        ('INSERT INTO "orders" ("user_id", "total") VALUES (%s, %s) RETURNING "orders"."id"', ["orders"], "insert"),
        ('UPDATE "orders" SET "status" = %s WHERE "orders"."id" = %s', ["orders"], "update"),
        ('DELETE FROM "payments" WHERE "payments"."id" IN (%s, %s)', ["payments"], "delete"),
        (
            (
                'SELECT "posts"."id" FROM "posts" INNER JOIN "users" ON ("posts"."user_id" = "users"."id") '
                'WHERE "users"."name" = %s'
            ),
            ["posts", "users"],
            "select",
        ),
        ("SELECT `users`.`id` FROM `users` WHERE `users`.`name` = %s", ["users"], "select"),
        # psycopg / SQLAlchemy named style
        ("SELECT users.id FROM users WHERE users.name = %(name_1)s", ["users"], "select"),
        ('SELECT "users"."id" FROM "users" WHERE "users"."name"::text LIKE %s', ["users"], "select"),
    ],
)
def test_django_placeholders(statement, tables, operation):
    assert sql.tables(statement) == tables
    assert sql.operation(statement) == operation


def test_fingerprint_folds_django_placeholders():
    two = 'SELECT "posts"."id" FROM "posts" WHERE "posts"."user_id" IN (%s, %s)'
    three = 'SELECT "posts"."id" FROM "posts" WHERE "posts"."user_id" IN (%s, %s, %s)'
    assert (
        sql.fingerprint(two)
        == sql.fingerprint(three)
        == 'SELECT "posts"."id" FROM "posts" WHERE "posts"."user_id" IN (?)'
    )
    assert sql.fingerprint("SELECT * FROM t WHERE a = %(a)s AND b = %s") == "SELECT * FROM t WHERE a = ? AND b = ?"
    assert sql.fingerprint("SELECT * FROM t WHERE a LIKE '%%x%%'") == "SELECT * FROM t WHERE a LIKE ?"


def test_never_raises():
    rng = random.Random(42)
    alphabet = [
        "(",
        ")",
        "'",
        '"',
        "`",
        "[",
        "]",
        "\\",
        "/*",
        "*/",
        "--",
        "$1",
        "?",
        "%s",
        "%(a)s",
        "%",
        ":",
        "::",
        ",",
        ".",
        " ",
        "\n",
        "FROM",
        "JOIN",
        "WITH",
        "AS",
        "UPDATE",
        "USING",
        "INTO",
        "SELECT",
        "VALUES",
        "x",
        "1",
        "é",
    ]
    for _ in range(1000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(40)))
        for f in FIELDS:
            getattr(sql, f)(text)


def test_bytes_and_none():
    assert sql.tables(b"SELECT * FROM users WHERE data = '\xff\xfe'") == ["users"]
    assert sql.tables(None) == []
    assert sql.operation(None) == "other"
