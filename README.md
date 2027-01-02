pytest-query
======

Assertions on the SQL your code runs, for Django and SQLAlchemy: which tables it
touches, how often, and whether it has an N+1.

```python
from pytest_query import assert_no_n_plus_one, assert_only_queries, assert_only_writes, assert_queries

with assert_queries(User, exactly=1):
    User.objects.first()

with assert_only_queries(User, Order, Payment):
    checkout(user)

with assert_only_writes({Order: 2, Payment: 1}):
    checkout(user)

with assert_no_n_plus_one():
    client.get("/users")
```

When a table or a count is wrong, the failure lists every query the block made,
each with the line of your code that ran it. A `*` marks the ones at fault:

```python
with assert_only_queries({User: 1, Order: 1}):
    checkout(user)
```

```
expected block to only query 'shop_user' exactly 1 time and 'shop_order' exactly 1 time
  shop_user: 1 (ok)
  shop_order: 2 (expected exactly 1 time)
  shop_payment: 1 (not listed)
  - SELECT "shop_user"."id", "shop_user"."name" FROM "shop_user" WHERE "shop_user"."id" = %s LIMIT 21  [1]  (shop_user)
      from shop/checkout.py:5 in checkout
  * INSERT INTO "shop_order" ("user_id", "total", "status") VALUES (%s, %s, %s) RETURNING "shop_order"."id"  [1, 10, 'new']  (shop_order)
      from shop/checkout.py:6 in checkout
  * INSERT INTO "shop_payment" ("order_id", "amount") VALUES (%s, %s) RETURNING "shop_payment"."id"  [1, 10]  (shop_payment)
      from shop/checkout.py:7 in checkout
  * UPDATE "shop_order" SET "status" = %s WHERE "shop_order"."id" = %s  ['paid', 1]  (shop_order)
      from shop/checkout.py:8 in checkout
```

It works under pytest and `unittest`, in sync and async code. Coming from another
library? Here's [how it compares](https://github.com/dpep/pytest-query/blob/main/docs/comparison.md).


## Installation

```sh
pip install pytest-query
```

It supports Python 3.11+, with Django 5.2+ or SQLAlchemy 2.0+. It reads SQLite,
Postgres and MySQL syntax; CI runs on SQLite and Postgres.

There's nothing to configure. Import an assertion and put the code under test in
its block, with the setup outside:

```python
import pytest
from pytest_query import assert_no_n_plus_one, assert_queries

from shop.models import Post, User


@pytest.fixture
def users(db):
    # two or more, so an N+1 has something to repeat
    for name in ["ada", "grace"]:
        User.objects.create(name=name).posts.create(title="hello")


def test_users_page(client, users):
    with assert_no_n_plus_one(), assert_queries(exactly=2):
        client.get("/users")


@assert_queries(Post, exactly=1)
def test_loading_posts(db, user):
    list(user.posts.all())
```

Every assertion is also a decorator, as in the last test. The `db` and `client`
fixtures come from [pytest-django](https://pytest-django.readthedocs.io); `user`
stands for a fixture of your own.


## Queries and writes

| | queries | writes |
|---|---|---|
| **at least** these | `assert_queries` | `assert_writes` |
| **only** these | `assert_only_queries` | `assert_only_writes` |
| **none** of these | `assert_no_queries` | `assert_no_writes` |

**At least** checks its targets and lets the rest through. **Only** also fails
on any table you didn't list. **None** fails on any of its targets or, with no
targets, on any query or write at all. The writes column ignores reads.

```python
with assert_queries(User):
    checkout(user)  # passes, though checkout writes orders and payments
with assert_only_queries(User, Order, Payment):
    checkout(user)
with assert_only_writes({Order: 2, Payment: 1}):
    checkout(user)
with assert_no_writes(User):
    checkout(user)
```

A target is a model, a table name, or a compiled regex searched in the SQL.
Django names a model's table `app_model`, so `Order` in an app called `shop` is
`shop_order`. A name that can't be the table you mean, such as a typo or
`"shop.Order"`, is refused with the fix. A Django field is a target too:
`assert_no_queries(User.signature_html)` checks that a deferred column is
[never loaded](https://github.com/dpep/pytest-query/blob/main/docs/assertions.md#columns).

Count with `exactly`, or with `at_least` and `at_most`. Per-target counts go
in a dict, or in keywords for table names. A count is an int or a `(min, max)`
tuple:

```python
with assert_queries(Order, "shop_payment"):
    checkout(user)
with assert_queries(re.compile(r"COUNT\(")):
    User.objects.count()
with assert_queries(exactly=4):
    checkout(user)  # every query, like assertNumQueries
with assert_queries({User: 1, Order: (1, None)}):
    checkout(user)
with assert_queries(shop_user=1, shop_order=(1, None)):
    checkout(user)  # the same, by table name
```

A target without a count means at least once, in an `only` assertion too. To
allow a table without requiring it, give it `(0, None)`.

The [assertions guide](https://github.com/dpep/pytest-query/blob/main/docs/assertions.md) has the rest: narrowing by SQL,
multiple databases, decorating fixtures, and exactly what counts.


## N+1 queries

```python
with assert_no_n_plus_one():
    for user in User.objects.prefetch_related("posts"):
        list(user.posts.all())
```

An N+1 is the same read, repeated from the same call stack. If you have one you
can't fix yet, `assert_n_plus_one` pins it, and fails once it's gone:

```python
with assert_n_plus_one(Post):
    for user in User.objects.all():
        list(user.posts.all())
```

Both take targets, to ask only about N+1s on those. To allow a known N+1 and
guard the rest, use `exclude=`. For bulk code, `assert_no_n_plus_one(writes=True)`
also fails on a write made once per row. The [N+1 guide](https://github.com/dpep/pytest-query/blob/main/docs/n-plus-one.md) has the
exact rule, and how it treats pagination, requests and tasks.


## Custom assertions

`capture_queries` returns the block's queries, for anything the assertions don't
cover. Every assertion also returns them from `with ... as`:

```python
with capture_queries() as queries:
    checkout(user)

assert queries.tables == ["shop_user", "shop_order", "shop_payment"]
assert len(queries.writes.touching(Order)) == 2
```

`queries.fingerprints` is each query's SQL with its values replaced by `?`, ready
to [snapshot](https://github.com/dpep/pytest-query/blob/main/docs/capture-queries.md#snapshots). The
[capture_queries reference](https://github.com/dpep/pytest-query/blob/main/docs/capture-queries.md) lists everything else.


## SQLAlchemy

Queries are recorded at the engine, so a `Session`, an `AsyncSession` and a raw
`Connection` all count. A target is a model, `Model.__table__`, or its
`__tablename__`:

```python
from sqlalchemy import select
from sqlalchemy.orm import selectinload


def test_users_and_posts(session):
    with assert_no_n_plus_one(), assert_queries(exactly=2):
        for user in session.scalars(select(User).options(selectinload(User.posts))):
            list(user.posts)


async def test_users_async(async_session):
    with assert_queries(User, exactly=1):
        (await async_session.scalars(select(User))).all()
```

Testing a web app, such as FastAPI? Put one request in each
`assert_no_n_plus_one` block: only Django's requests are
[kept apart](https://github.com/dpep/pytest-query/blob/main/docs/n-plus-one.md#requests-and-tasks).


## Good to know

- **Everything inside the block counts**, including your own lookups and lazy
  fixtures. A count higher than you expect usually means setup in the block.
- **So does whatever the block sets off**: signals, `on_commit` callbacks that
  run inside it, and queries from other threads, such as a live server's.
- **Transactions don't count**: BEGIN, COMMIT, ROLLBACK and savepoints are
  ignored, so `atomic()` and `TestCase` can't break a count. `assertNumQueries`
  counts them, so [expect lower counts](https://github.com/dpep/pytest-query/blob/main/docs/comparison.md#migrating-from-assertnumqueries)
  when you migrate.
- **An N+1 needs at least two rows in the loop.** With one row, nothing repeats,
  and `assert_no_n_plus_one` passes whatever the code does.
- **If the block raises, nothing is asserted**, and the exception propagates.


## Ignored queries

To leave out app noise, such as feature-flag lookups, give patterns. A str is
text the SQL contains, and a compiled regex is searched. Both see the SQL's
comments, so they can match a query-log tag.

For the whole run, list strs in the `ignore_queries` option:

```toml
# pyproject.toml
[tool.pytest.ini_options]
ignore_queries = ['FROM "waffle_flag"', "/* healthcheck */"]
```

```ini
# pytest.ini
[pytest]
ignore_queries =
    FROM "waffle_flag"
    /* healthcheck */
```

For one test, use the marker. For one block or function, use the context manager
and decorator of the same name:

```python
@pytest.mark.ignore_queries("waffle_flag")
def test_dashboard(client, users):
    with assert_only_queries(User):
        client.get("/dashboard")


def test_dashboard_block(client, users):
    with ignore_queries(re.compile(r"\bwaffle_flag\b")), assert_only_queries(User):
        client.get("/dashboard")
```

An assertion that finds too few queries says how many were ignored, and by which
pattern.


## Documentation

- [Assertions guide](https://github.com/dpep/pytest-query/blob/main/docs/assertions.md): targets, counts, what counts, databases, decorators
- [N+1 guide](https://github.com/dpep/pytest-query/blob/main/docs/n-plus-one.md): the exact rule, narrowing, pinning, requests and tasks
- [capture_queries reference](https://github.com/dpep/pytest-query/blob/main/docs/capture-queries.md): the query collection, and snapshots
- [Compared with other libraries](https://github.com/dpep/pytest-query/blob/main/docs/comparison.md)
- [Changelog](https://github.com/dpep/pytest-query/blob/main/CHANGELOG.md)


## Contributing

Yes please  :)

```sh
python -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e . --group dev
script/check.sh
```

`script/check.sh` runs the tests, `ruff check` and `ruff format --check`. The
tests use SQLite; to run them on Postgres too:

```sh
docker run --rm -d -p 127.0.0.1:5432:5432 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18
.venv/bin/pip install --group postgres
TEST_DB=postgres PGHOST=localhost PGUSER=postgres script/check.sh
```

pytest-query is a sibling of the Ruby gem
[rspec-query](https://github.com/dpep/rspec-query), and both read SQL the same
way: `tests/test_sql.py` checks this reader against the gem's output on more than
2,000 statements. To change how SQL is read, change both, then regenerate that
output with [`dump_ruby_corpus.rb`](https://github.com/dpep/pytest-query/blob/main/tests/tools/dump_ruby_corpus.rb).


----
[![installs](https://img.shields.io/pypi/dm/pytest-query?label=installs)](https://pypi.org/project/pytest-query)
