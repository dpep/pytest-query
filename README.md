pytest-query
======

Assertions on the SQL a block runs, for Django and SQLAlchemy: which tables it
touches, how often, and whether it has an N+1.

```python
from pytest_query import assert_queries, assert_only_queries, assert_writes, assert_no_n_plus_one

with assert_queries(User, exactly=1):
    User.objects.first()

with assert_only_queries("users", "orders", "payments"):
    checkout(user)

with assert_writes({"orders": 2, "payments": 1}):
    checkout(user)

with assert_no_n_plus_one():
    client.get("/users")
```

Each assertion records its block's queries, reads the tables from the SQL, and
on failure lists every query with its params, tables and call site. There's
nothing to set up. It works under pytest and `unittest`, with any database
Django or SQLAlchemy supports.

A Python port of [rspec-query](https://github.com/dpep/rspec-query). The SQL
reader is the same algorithm, checked against the gem's own output on more than
2,000 statements.


## Installation

```sh
pip install pytest-query
```

Every assertion is a context manager, and a decorator:

```python
import pytest
from pytest_query import assert_no_n_plus_one, assert_queries


@pytest.mark.django_db
def test_users_page(client, users):  # seed two or more, so an N+1 has something to repeat
    with assert_no_n_plus_one(), assert_queries(exactly=2):
        client.get("/users")


@assert_queries("posts", exactly=1)
def test_loading_posts(db, user):
    list(user.posts.all())
```


## Good to know

- **Everything inside the `with` counts**, including your own lookups and lazy
  fixtures. Do setup before the block.
- **So does whatever the block sets off**: signals, `on_commit` callbacks that
  run inside it, and queries from other threads, such as a live server's.
- **Transactions don't count**: BEGIN, COMMIT, ROLLBACK and savepoints are
  ignored, so `atomic()` and `TestCase` can't break a count.
- **An N+1 needs at least two rows.** With one, nothing repeats, and
  `assert_no_n_plus_one` passes whatever the code does.
- **If the block raises, nothing is asserted**, and the exception propagates.


## assert_queries

```python
with assert_queries():
    ...  # at least one query
with assert_no_queries():
    ...  # no queries at all
```

Give it targets to say what was queried. A target is a table name, a model, or
a compiled regex searched in the SQL:

```python
with assert_queries("users"):
    ...  # a table name
with assert_queries(Order):
    ...  # a model's table
with assert_queries(re.compile(r"COUNT\(")):
    ...  # any query whose SQL matches
with assert_no_queries("payments", Refund):
    ...  # touches none of them
```

Count with one of `exactly`, `at_least`, `at_most` or `between`, which counts
every query with no target, or put per-target counts in a dict. A count is an
int, or a `(min, max)` tuple with `None` for no limit:

```python
with assert_queries(exactly=4):
    ...  # every query, like assertNumQueries
with assert_queries(Order, exactly=2):
    ...
with assert_queries(between=(1, 3)):
    ...
with assert_queries({"users": 1, Order: 2}):
    ...
with assert_queries({"orders": (1, 3), re.compile(r"COUNT\("): 1}):
    ...
```

A query counts once for each table it names, so a join counts for both tables.

`matching=` narrows to queries whose SQL matches before targets and counts
apply: a compiled regex is searched, a str matched as a substring.

```python
with assert_queries("orders", matching="UPDATE", exactly=1):
    ...
```


## assert_only_queries

`assert_queries` means "at least these": the block can touch other tables too.
`assert_only_queries` means "only these": it also fails if any query touches a
table you didn't list.

```python
with assert_queries("users"):
    ...  # passes, though checkout writes orders and payments
with assert_only_queries("users", "orders", "payments"):
    ...
with assert_only_queries({"users": 1, "orders": 2, "payments": 1}):
    ...
```

To allow a table without requiring it, give it `(0, None)`. A query with no
tables (`SELECT 1`) is allowed; DDL and `PRAGMA` aren't.


## assert_writes

Like `assert_queries`, counting only inserts, updates and deletes. A table
target counts only statements that write it, so
`DELETE FROM posts WHERE user_id IN (SELECT id FROM users)` writes `posts`, not
`users`.

```python
with assert_no_writes():
    ...
with assert_writes({"orders": 2, "payments": 1}):
    ...
with assert_no_writes("users"):
    ...
```


## assert_no_n_plus_one

```python
with assert_no_n_plus_one():
    for user in User.objects.prefetch_related("posts"):
        list(user.posts.all())

with assert_n_plus_one(on=Post):  # pin a known N+1, so its fix gets noticed
    for user in User.objects.all():
        list(user.posts.all())
```

An N+1 is the same read, repeated from the same call stack: two or more
SELECTs with the same SQL once values become `?`, run from the same lines of
your code, on the same database. The same lookup on two different lines isn't
one, and neither are writes.

Each Django request (and each Celery task, if Celery is installed) is its own
unit, so a page loaded twice isn't an N+1.

`on=` narrows to N+1s that touch the given tables, models or patterns, and
`exclude=` leaves those out, so you can allow a known N+1 and guard the rest.
`matching=` narrows by SQL.

```python
with assert_no_n_plus_one(exclude="comments"):
    ...  # a known N+1; guard the rest
```


## capture_queries

For assertions these don't cover, `capture_queries` returns the block's
queries. Every assertion also returns them from `with ... as`:

```python
with capture_queries() as queries:
    checkout(user)

assert queries.tables == ["users", "orders", "payments"]
assert len(queries.writes.touching(Order)) == 2
assert queries[0].source == "app/services/checkout.py:3 in checkout"
```

`Queries` is a sequence of `Query`, with `tables`, `reads`, `writes`,
`touching(target)`, `matching(pattern)` and `n_plus_ones()`. Each `Query` has
`sql`, `params`, `database`, `operation`, `tables`, `write_tables`,
`fingerprint`, `backtrace` and `source`.

A query's `fingerprint` is its normalized SQL, so a block's queries pipe
straight into a snapshot tool such as syrupy:

```python
assert [q.fingerprint for q in queries] == snapshot
```


## Failure messages

Every failure lists all the queries the block made, marking the ones behind
the failure with `*`. With several targets or `assert_only_queries`, a
per-target summary comes first.

```
expected block to only query 'users' exactly 1 time and 'orders' exactly 1 time
  users: 1 (ok)
  orders: 2 (expected exactly 1 time)
  payments: 1 (not listed)
  - SELECT "users"."id", "users"."name" FROM "users" WHERE "users"."id" = %s LIMIT 21  [1]  (users)
      from app/services/checkout.py:3 in checkout
  * INSERT INTO "orders" ("user_id", "total") VALUES (%s, %s) RETURNING "orders"."id"  [1, 10]  (orders)
      from app/services/checkout.py:4 in checkout
  * INSERT INTO "payments" ("order_id", "amount") VALUES (%s, %s) RETURNING "payments"."id"  [1, 10]  (payments)
      from app/services/checkout.py:5 in checkout
  * UPDATE "orders" SET "status" = %s WHERE "orders"."id" = %s  ['paid', 1]  (orders)
      from app/services/checkout.py:6 in checkout
```

The call site is the nearest line of your code, outside installed packages and
the standard library, relative to the project root. In a project with more
than one database, the tables end with the query's database, as in
`(audits @replica)`: a Django database alias, or for SQLAlchemy the engine's
database (its driver, in memory), with `#2` and on for later engines of the
same name. A query from another thread ends with `(other thread)`. That includes
queries through Django's `async_client` and the async ORM: Django runs sync code
from async code in a worker thread (`sync_to_async`). They count all the same.


## Ignored queries

`pytest_query.ignore` lists queries that don't count. It starts as
`["transaction"]`; add a compiled regex to ignore app noise, or remove
`"transaction"` to count those. Patterns here see SQL comments, so they can
match a query-log tag.

```python
# conftest.py: for the whole run
import re
import pytest_query

pytest_query.ignore.append(re.compile(r"pg_try_advisory_lock"))
```

Under pytest, a change made inside a test lasts for that test.
`pytest_query.ignoring(...)` does the same for one block.


## Models

A Django model matches its `db_table` on the databases the router sends it to.
A SQLAlchemy model or `Table` matches its table name on every engine, like a
bare table name: SQLAlchemy doesn't tie a model to an engine. An abstract model raises,
and so do a proxy model and a single-table-inheritance subclass: they share
their parent's table, so their queries can't be told apart. The error names the
target to use instead.


## Compared with other libraries

- **`assertNumQueries`, pytest-django's `django_assert_num_queries` and
  `django_assert_max_num_queries`** count every query on one database.
  `assert_queries(exactly=n)` and `assert_queries(at_most=n)` do the same across
  every database, and the failure says which line made each query.
- **django-assert-model-queries** counts queries per model. Here a target can
  be a table, a model or a pattern, and `assert_only_queries` and
  `assert_writes` cover the cases a count can't.
- **django-zeal and nplusone** detect N+1s by hooking the ORM's lazy loading,
  usually turned on for the whole test run. `assert_no_n_plus_one` reads the
  SQL instead, so it also catches N+1s from raw SQL and repeated `get()`, and it
  goes on the block you care about. zeal also catches `.only()` and `.defer()`
  N+1s and nplusone flags unused eager loads, which this doesn't.


## Contributing

Yes please  :)

```sh
python -m venv .venv
.venv/bin/pip install -e . --group dev
script/check.sh
```

`script/check.sh` runs the tests, `ruff check` and `ruff format --check`.

`tests/test_sql.py` checks the SQL reader against `tests/data/ruby_sql_corpus.json`,
rspec-query's own output, stamped with the gem's version and commit. After
changing the tokenizer in both projects, regenerate it (needs Ruby 3.3 or
newer):

```sh
ruby tests/tools/dump_ruby_corpus.rb /path/to/rspec-query > tests/data/ruby_sql_corpus.json
```


----
[![Coverage Status](https://coveralls.io/repos/github/dpep/pytest-query/badge.svg?branch=main)](https://coveralls.io/github/dpep/pytest-query?branch=main)
[![installs](https://img.shields.io/pypi/dm/pytest-query?label=installs)](https://pypi.org/project/pytest-query)
