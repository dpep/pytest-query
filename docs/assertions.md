# Queries and writes

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

| | queries | writes |
|---|---|---|
| **at least** these | `assert_queries` | `assert_writes` |
| **only** these | `assert_only_queries` | `assert_only_writes` |
| **none** of these | `assert_no_queries` | `assert_no_writes` |

All six share one grammar for targets. The first two rows take counts as well.
Learn both on `assert_queries`; the other sections cover only what differs.

## assert_queries

```python
with assert_queries():
    User.objects.count()  # at least one query
with assert_no_queries():
    user.name  # no queries at all
```

Give it targets to say what was queried. A target is a model, a table name, a
[Django field](#columns), or a compiled regex searched in the SQL:

```python
with assert_queries(Order):
    checkout(user)  # the model's table
with assert_queries("shop_order"):
    checkout(user)  # a table name
with assert_queries(re.compile(r"COUNT\(")):
    User.objects.count()  # any query whose SQL matches
```

Django names a model's table `app_model`, so `Order` in an app called `shop` is
`shop_order`. For a many-to-many table, target its through model, such as
`Post.tags.through`. For SQLAlchemy, `Model.__table__` works as a target too.

With several targets, `assert_queries` needs each of them and
`assert_no_queries` needs none of them:

```python
with assert_queries(User, Order):
    checkout(user)
with assert_no_queries(Post, Refund):
    checkout(user)
```

A query touches every table it names, so a join counts for both tables. Table
names match ignoring case, as unquoted SQL names do.

A bare name matches any schema's table: `"shop_user"` matches
`public.shop_user`, and the reverse. Two different schemas never match. Two
targets that match the same table are refused, so list it once. If two models'
tables are `users` and `audit.users`, list the first, which matches both.

A model target needs its own table. A Django proxy model and a SQLAlchemy
single-table-inheritance subclass share their parent's, so their queries can't
be told apart. They're refused, with the target to use instead, and so is an
abstract model.


## Columns

A Django model's field targets its column, to check that a deferred one is never
loaded:

```python
with assert_no_queries(User.signature_html):
    client.get("/users")
```

It matches any query that names that column of that table, in a `WHERE` or an
`INSERT` as well as a `SELECT` list, or that selects every column with `*`. Write
it as `User.signature_html` or `User._meta.get_field("signature_html")`. A foreign
key's column is `Post.user_id`. A misspelled field is Python's or Django's own
error.

In raw SQL, a column with no table in front (`SELECT name FROM users JOIN posts`)
could belong to any table in the query, so it matches for each of them.

Fields work in `assert_queries`, `assert_no_queries` and the
[N+1 assertions](n-plus-one.md). The `only` and `writes` assertions take tables.


## Counts

Count with `exactly`, or with `at_least` and `at_most`, alone or together:

```python
with assert_queries(exactly=4):
    checkout(user)  # every query, like assertNumQueries
with assert_queries(Order, exactly=2):
    checkout(user)
with assert_queries(at_most=5):
    checkout(user)
with assert_queries(Order, at_least=1, at_most=3):
    checkout(user)
```

A count takes one target, or none to count every query. For several targets,
put per-target counts in a dict, or any other `Mapping`. A count is an int, or a
`(min, max)` tuple with `None` for no limit on that side:

```python
with assert_queries({User: 1, Order: 2}):
    checkout(user)
with assert_queries({"shop_order": (1, 3), re.compile(r"COUNT\("): 1}):
    checkout(user)
    Order.objects.count()
with assert_queries(User, {Payment: 1}):
    checkout(user)  # a bare target means "at least once"
```

Tables can be keywords instead:

```python
with assert_only_queries(shop_user=1, shop_order=2, shop_payment=1):
    checkout(user)
```

A keyword is a table name, never a model's: `Order=2` is refused, so use
`{Order: 2}`. Use a dict too for a name with a schema, or one that's also an
option, such as `matching`.

Counts are per table, not per statement. A join counts once for each table it
touches, so per-table counts can add up to more than the queries made. Pin the
total with a count that has no target:

```python
with assert_queries({Post: 1, User: 1}):
    list(Post.objects.select_related("user"))
with assert_queries(exactly=1):
    list(Post.objects.select_related("user"))
```


## What counts

Every query made while the block is open counts, except transactions and
[ignored queries](../README.md#ignored-queries). That includes:

- setup inside the block, such as your own lookups or a lazy fixture. A count
  higher than you expect usually means this.
- signals, and `on_commit` callbacks that run inside the block.
- queries from other threads, such as a live server's or FastAPI's
  `TestClient`. The listing marks them `(other thread)`. Tests running at the
  same time in one process, such as under a thread-based parallel runner, see
  each other's queries.
- Django's async ORM and `async_client`, which run queries in a worker thread.
  They're marked `(other thread)` too, with the line that awaited them.
- schema changes and `PRAGMA`s. Run them before the block.

Postgres `COPY` through psycopg's `cursor.copy()` doesn't count: it bypasses the
`execute` calls that queries are recorded from. So `assert_no_writes` passes
even when a `COPY` writes rows.

To share an in-memory SQLite database with FastAPI's `TestClient`, create the
SQLAlchemy engine with `poolclass=StaticPool` and
`connect_args={"check_same_thread": False}`.


## assert_only_queries

`assert_queries` means "at least these": the block can touch other tables too.
`assert_only_queries` means "only these": it also fails if any query touches a
table you didn't list.

```python
with assert_queries(User):
    checkout(user)  # passes, though checkout writes orders and payments
with assert_only_queries(User, Order, Payment):
    checkout(user)
with assert_only_queries({User: 1, Order: 2, Payment: 1}):
    checkout(user)
```

It takes the same targets and counts as `assert_queries`, and you can mix bare
targets with a dict. A bare target means at least once, so seed rows for every
table you list: `prefetch_related("posts__comments")` never queries comments
when there are no posts. To allow a table without requiring it, give it
`(0, None)`. A compiled regex allows the queries it matches, whatever they
touch.

```python
with assert_only_queries(User, Order, {Payment: (0, None)}):
    checkout(user)
```

Every query counts, reads included, and that covers reads you didn't write
yourself. After `session.commit()`, SQLAlchemy's `expire_on_commit` reloads an
object you touch with a SELECT:

```python
user = User(name="ada")
with assert_only_queries({"users": 2}):  # the INSERT, and the reload
    session.add(user)
    session.commit()
    user.name
```

A SELECT with no tables (`SELECT 1`) is always allowed. Any other statement that
names no table, such as a `PRAGMA`, counts as unlisted.

With [`matching=`](#narrowing-with-matching), only the queries that match are
judged, and the rest are ignored. This checks that the only rows the block locks
are accounts:

```python
with assert_only_queries(Account, matching="FOR UPDATE"):
    transfer(source, target)
```

It goes by every table the query names, so a locking query that joins another
table fails, even if `OF` leaves that table unlocked. To allow queries by their
SQL, list a compiled regex as a target instead.


## Writes

`assert_writes` is `assert_queries` counting only inserts, updates and deletes.
Reads in the block are ignored, and so are writes to tables you didn't list.

```python
with assert_no_writes():
    User.objects.count()
with assert_writes({Order: 2, Payment: 1}):
    checkout(user)
with assert_no_writes(User):
    checkout(user)
```

A target counts only the statements that write to that table. A table that's
only read in a subquery or join doesn't count:

```python
with assert_writes(Post), assert_no_writes(User):
    Post.objects.filter(user__in=User.objects.filter(name="ada")).update(title="hi")
```

`assert_only_writes` also fails on a write to any other table. It goes by the
tables written, so an `INSERT ... SELECT` may read others:

```python
with assert_only_writes(Order, Payment):
    checkout(user)  # and reads users
with assert_only_writes({Order: 2, Payment: (0, None)}):
    checkout(user)
```

As in `assert_only_queries`, a target without a count is written at least once,
`(0, None)` allows a table without requiring it, a compiled regex allows the
writes it matches, and `matching=` narrows first.


## Narrowing with matching

`matching=` keeps only the queries whose SQL matches, then applies the targets
and counts to what's left. A compiled regex is searched. A str is text the SQL
contains, not a table name as it is in a target:

```python
with assert_queries(Order, matching="UPDATE", exactly=1):
    checkout(user)
with assert_writes(Order, matching=re.compile(r"^INSERT"), exactly=1):
    checkout(user)
```

Patterns skip SQL comments, so a query-log tag can't satisfy one.

A str is matched exactly, and ORMs write keywords in capitals and quote names.
If it matches nothing, but a query the block made differs only in case, quotes,
spacing or the spelling of a keyword, it's refused:

```
ValueError: 'for update' matches no query as written, but one has 'FOR UPDATE'
```

A compiled regex is never refused. It can match nothing and so pass a negative
assertion, such as `assert_no_queries`, as can a str with a misspelled name. Try
those in the positive form first.


## Names it refuses

A str that can't be the table you mean would match no query, and so pass any
assertion that expects none. It's refused, with the fix, before the block runs.

A name close to one of your models' tables, but not one of them, is a typo:

```
ValueError: 'shop_usr' names no model's table; did you mean 'shop_user'? To target it anyway, use a compiled regex: re.compile(r'\bshop_usr\b')
```

A model's class name, in its exact case, or its Django label isn't its table's
name:

```
ValueError: 'shop.Order' names a model, not a table; target the model, Order, or its table, 'shop_order'
```

A statement keyword is SQL, and so is a str with whitespace, `(` or `*` in it,
such as `"COUNT(*)"`:

```
ValueError: 'INSERT' is a SQL keyword; to match SQL, use a compiled regex: re.compile(r'\bINSERT\b')
```

`queries.touching()` refuses the same names.

The check reads your models, never the database: Django's models (an M2M's
table included) and SQLAlchemy's mapped tables. A name close to no model's
table passes, and so does a schema-qualified one (`reporting.orders`). A raw
table close to a model's table, such as a temporary `shop_users` beside the
`shop_user` model, needs the regex.


## Databases

A Django model matches its table on the databases the router sends it to. A
table name, and a SQLAlchemy model, match on every database: SQLAlchemy doesn't
tie a model to an engine.

If a Django project has more than one database, the listing ends each query's
tables with its database, as in `(audits @replica)`. Without Django, it does so
when the block's queries reach more than one. A Django database is named by its
alias. A SQLAlchemy one is named by its URL: the file for SQLite (`app.db`),
`name@host:port` for a server, and `:memory:` for every in-memory SQLite engine.


## Decorators

Every assertion is a decorator, and so is `ignore_queries`. They work on
functions, coroutine functions, generators, async generators and yield fixtures,
and above `@classmethod` and `@staticmethod`. On a test class, decorate its
methods.

```python
class TestCheckout:
    @assert_writes({Order: 2, Payment: 1})
    def test_writes_an_order(self, user):
        checkout(user)


@pytest.fixture
@assert_no_writes()
def loaded_user(user):
    return User.objects.get(pk=user.pk)
```

Each call is its own block, checked when the call returns or the generator
finishes. If the function calls itself, the outer block also counts the inner
calls' queries.

On a fixture, put the assertion under `@pytest.fixture`. Above it, pytest doesn't
find the fixture.

A decorated yield fixture's block stays open until teardown, so it counts the
test body too, and a failure shows as a teardown error. To guard only the
setup, use `with` around those lines:

```python
@pytest.fixture
def loaded_user(user):
    with assert_no_writes():
        loaded = User.objects.get(pk=user.pk)
    yield loaded
```


## Reading a failure

A failure marks the queries behind it with a `*`. When the block made queries it
shouldn't have, only those are listed, with a count of the rest; run pytest with
`-vv` to list every query, in order. When a count came up short, every query is
listed, since the one you expected may have gone to another table.

Each entry shows the SQL, its params, the tables it touched, and the nearest line
of your code that ran it, relative to the project root. With several targets, and
in the `only` assertions, a summary per target comes first.
`assert_no_n_plus_one` lists only [the repeated queries](n-plus-one.md).

The traceback leaves out pytest-query's own frames; `--full-trace` shows them. A
decorated test is checked after it returns, so its traceback has no line of
yours. The listing's `from` lines say where each query ran.
