pytest-query
======

Assertions on the SQL a block runs, for Django and SQLAlchemy: which tables it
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

Each assertion records its block's queries, reads the tables from the SQL, and
on failure lists the queries, each with the line of your code that ran it.
There's nothing to set up. It works under pytest and `unittest`, with any
database Django or SQLAlchemy supports. Coming from another library? Here's
[how it compares](docs/comparison.md).

A Python port of [rspec-query](https://github.com/dpep/rspec-query). The SQL
reader is the same algorithm, checked against the gem's own output on more than
2,000 statements.


## Installation

```sh
pip install pytest-query
```

It's a pytest plugin, so there's nothing to import in `conftest.py`. The
`django` and `sqlalchemy` extras also install the ORM, at a version it supports:
`pip install "pytest-query[django]"`.

Every assertion is a context manager and a decorator. Put the code under test
in the block and the setup outside it:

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

The Django examples assume [pytest-django](https://pytest-django.readthedocs.io),
which provides `db` and `client`, with `DJANGO_SETTINGS_MODULE` set. The other
fixtures, such as `user`, are your own.

A target is a model or a table name. Django names a model's table
`app_model`, so `Order` in an app called `shop` is `shop_order`. Targeting the
model saves remembering that. A name that can't be the table you mean, such as a
typo or `"shop.Order"`, is refused with the fix.


## Good to know

- **Everything inside the `with` counts**, including your own lookups and lazy
  fixtures. Do setup before the block.
- **So does whatever the block sets off**: signals, `on_commit` callbacks that
  run inside it, and queries from other threads, such as a live server's. Tests
  running at the same time in one process see each other's queries.
- **Transactions don't count**: BEGIN, COMMIT, ROLLBACK and savepoints are
  ignored, so `atomic()` and `TestCase` can't break a count.
- **Schema changes do.** Create tables and run `PRAGMA`s before the block;
  `assert_only_queries` fails on them.
- **An N+1 needs at least two rows in the loop.** One user with ten posts runs
  `user.posts.all()` once; two users run it twice. With one row,
  `assert_no_n_plus_one` passes whatever the code does.
- **If the block raises, nothing is asserted**, and the exception propagates.


## assert_queries

```python
with assert_queries():
    User.objects.count()  # at least one query
with assert_no_queries():
    user.name  # no queries at all
```

Give it targets to say what was queried: a model, a table name, or a compiled
regex searched in the SQL. Count with `exactly`, or with `at_least` and
`at_most`, alone or together. Per-target counts go in a dict:

```python
with assert_queries(Order, "shop_payment"):
    checkout(user)
with assert_queries(re.compile(r"COUNT\(")):
    User.objects.count()
with assert_queries(exactly=4):
    checkout(user)  # every query, like assertNumQueries
with assert_queries({User: 1, Order: (1, None)}):
    checkout(user)
```

The [assertions guide](docs/assertions.md) covers counts, narrowing with
`matching=`, databases, and what counts.


## At least, only, or none

| | queries | writes |
|---|---|---|
| **at least** these | `assert_queries` | `assert_writes` |
| **only** these | `assert_only_queries` | `assert_only_writes` |
| **none** of these | `assert_no_queries` | `assert_no_writes` |

**At least** checks its targets and lets the rest through. **Only** also fails
on any table you didn't list. **None** fails on any of its targets, or, with no
targets, on any query or write at all.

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

The writes column ignores reads, so `assert_only_writes` leaves out `User`,
which `checkout` only reads. The queries column counts every query, reads
included. After `session.commit()`, for example, SQLAlchemy's
`expire_on_commit` reloads an object you touch with a SELECT, and
`assert_only_queries` counts it.

A target without a count means at least once, in an `only` assertion too. To
allow a table without requiring it, give it `(0, None)`.


## assert_no_n_plus_one

```python
with assert_no_n_plus_one():
    for user in User.objects.prefetch_related("posts"):
        list(user.posts.all())
```

An N+1 is the same read, repeated from the same call stack. `assert_n_plus_one`
says a block has one, so you hear when someone fixes it:

```python
with assert_n_plus_one(Post):
    for user in User.objects.all():
        list(user.posts.all())
```

Both take targets, to ask only about N+1s on those. `exclude=` leaves targets
out, so you can allow a known N+1 and guard the rest. A pagination loop of three
pages or more repeats its `OFFSET` query, so it's flagged too; leave it out with
`exclude=`. The [N+1 guide](docs/n-plus-one.md) has the exact rule and the edge cases.


## capture_queries

For assertions these don't cover, `capture_queries` returns the block's
queries. Every assertion also returns them from `with ... as`:

```python
with capture_queries() as queries:
    checkout(user)

assert queries.tables == ["shop_user", "shop_order", "shop_payment"]
assert len(queries.writes.touching(Order)) == 2
```

`fingerprints` is the SQL of each query with values replaced by `?`, so it
holds still between runs. That makes it a good fit for a snapshot, with
[syrupy](https://github.com/syrupy-project/syrupy)'s `snapshot` fixture:

```python
def test_checkout_sql(user, snapshot):
    with capture_queries() as queries:
        checkout(user)

    assert queries.fingerprints == snapshot
```

Run `pytest --snapshot-update` to write the snapshot, and again whenever the SQL
changes on purpose. The [capture_queries reference](docs/capture-queries.md)
lists what the collection and each query offer.


## SQLAlchemy

Queries are recorded at the engine, so a `Session`, an `AsyncSession` and a raw
`Connection` all count, with nothing to set up. A target is a model,
`Model.__table__`, or its `__tablename__`:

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

An async query's call site is the line that awaited it.

FastAPI's `TestClient` runs the app in another thread. With in-memory sqlite,
give the engine `StaticPool` and `check_same_thread=False`, so both threads
share one database:

```python
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
```

The app's queries count, marked `(other thread)`. Each Django request is kept
apart when finding N+1s, but a FastAPI one isn't, so put one request in each
`assert_no_n_plus_one` block.


## Failure messages

A failure lists all the queries the block made, marking the ones behind the
failure with `*`. `assert_queries` and `assert_writes` with several targets, and
the `only` assertions, put a per-target summary first.
`assert_no_n_plus_one` lists only [the repeated queries](docs/n-plus-one.md).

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

Each entry shows the SQL on one line, its params (psycopg's number wrappers as
plain numbers), the tables it touched, and the nearest line of your code that
ran it, relative to the project root. In a project with more than one database,
the tables end with the query's database, as in `(audits @replica)`. A query
from another thread ends with `(other thread)`.

The traceback leaves out pytest-query's own frames, so a `with` block's ends at
your `with` line. `--full-trace` shows them.


## Ignored queries

Transactions never count. To ignore app noise as well, give patterns, checked
against the SQL with its comments, so they can match a query-log tag. As in
`matching=`, a str is text the SQL contains, and a compiled regex is searched.
Ignored queries are left out of `capture_queries` and snapshots too. A failure
that finds too few queries says how many were ignored, and by which pattern.

For the whole run, list strs in the `ignore_queries` option, in `pytest.ini` or
`pyproject.toml`. The second one here ignores every query tagged with a
`/* healthcheck */` comment:

```ini
# pytest.ini
[pytest]
ignore_queries =
    FROM "waffle_flag"
    /* healthcheck */
```

```toml
# pyproject.toml
[tool.pytest.ini_options]
ignore_queries = ['FROM "waffle_flag"', "/* healthcheck */"]
```

For one test, use the marker, and for one block or function, the context manager
and decorator of the same name. Each takes strs or compiled regexes:

```python
@pytest.mark.ignore_queries("waffle_flag")
def test_dashboard(client, users):
    with assert_only_queries(User):
        client.get("/dashboard")


def test_dashboard_block(client, users):
    with ignore_queries(re.compile(r"\bwaffle_flag\b")), assert_only_queries(User):
        client.get("/dashboard")
```


## Documentation

- [Queries and writes](docs/assertions.md): targets, counts, what counts, refused names, databases, decorators
- [assert_no_n_plus_one](docs/n-plus-one.md): what counts as an N+1, narrowing, and requests, tasks and pagination
- [capture_queries](docs/capture-queries.md): the query collection, for custom assertions and snapshots
- [Compared with other libraries](docs/comparison.md)
- [CHANGELOG](CHANGELOG.md)


----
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
changing the tokenizer in both projects, regenerate it. It needs Ruby 3.3 or
newer:

```sh
rbenv exec ruby tests/tools/dump_ruby_corpus.rb /path/to/rspec-query > tests/data/ruby_sql_corpus.json
```


[![Coverage Status](https://coveralls.io/repos/github/dpep/pytest-query/badge.svg?branch=main)](https://coveralls.io/github/dpep/pytest-query?branch=main)
[![installs](https://img.shields.io/pypi/dm/pytest-query?label=installs)](https://pypi.org/project/pytest-query)
