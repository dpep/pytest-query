# assert_no_n_plus_one

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

```python
with assert_no_n_plus_one():
    for user in User.objects.all():
        list(user.posts.all())
```

```
expected block not to cause N+1 queries, but found 1:
  2x SELECT "shop_post"."id", "shop_post"."user_id", "shop_post"."title" FROM "shop_post" WHERE "shop_post"."user_id" = ?
      from tests/test_users.py:8 in test_users
```

`found 1` is the number of N+1s; `2x` is how often that one query ran.

The lines under it are your code, nearest first. When a library ran the query,
such as a serializer loading a relation, its line comes before yours:

```
  3x SELECT "shop_post"."id", "shop_post"."user_id", "shop_post"."title" FROM "shop_post" WHERE "shop_post"."user_id" = ?
      from rest_framework/serializers.py:737 in to_representation
           app/middleware.py:24 in __call__
           tests/test_users.py:8 in test_users
```

Preload, and it passes:

```python
with assert_no_n_plus_one():
    for user in User.objects.prefetch_related("posts"):
        list(user.posts.all())
```

**Seed at least two rows for the loop, whatever it's over.** One user with ten
posts runs `user.posts.all()` once; two users with a post each run it twice.
With one row, nothing repeats, and `assert_no_n_plus_one` passes whatever the
code does. If the loop branches, seed enough for one branch to run twice.


## What counts as an N+1

An N+1 is the same read, repeated from the same call stack: two or more SELECTs
with the same SQL once values become `?`, run from the same lines of your code,
on the same database. A loop over an unloaded relation does that. So does a loop
that calls `count()`, `exists()` or raw SQL for each row, or a function that
recurses and queries at each level.

The same lookup on two different lines isn't an N+1, whether the lines are yours
or a library's: Django's admin counts a changelist's rows from two places, one
query each. Neither are writes, which are often repeated on purpose, unless you
[ask for them](#repeated-writes).

Queries with no frame of your code, such as a generic view's template under a
live server, share an empty call stack, so repeats of one in a request, from the
same library line, are an N+1.


## Narrowing

Targets narrow to N+1s that touch any of the given models or tables, or match
any of the given patterns. `exclude=` takes one target or a list, and leaves
those out, so you can allow a known N+1 and guard the rest. `matching=` narrows
by SQL. They combine:

```python
with assert_no_n_plus_one(Post, Comment):
    client.get("/users")
with assert_no_n_plus_one(exclude=Comment):
    client.get("/users")  # a known N+1; guard the rest
with assert_no_n_plus_one(Post, matching="user_id"):
    client.get("/users")
```

Pagination repeats too. A loop over three pages or more runs the same
`LIMIT ? OFFSET ?` query from the same line, so it's flagged as an N+1. Leave
it out with `exclude=` on its table, or with a pattern:

```python
with assert_no_n_plus_one(exclude=re.compile(r"\bOFFSET\b")):
    for page in range(3):
        list(User.objects.order_by("id")[page * 2 : page * 2 + 2])
```


## Repeated writes

For a bulk endpoint, `writes=True` also fails on a write repeated from the same
call stack, such as a `save()` for each row:

```python
with assert_no_n_plus_one(writes=True):
    client.post("/members/bulk", {"ids": ids[:4]})
```

```
expected block not to cause N+1 reads or writes, but found 1:
  4x INSERT INTO "team_member" ("user_id") VALUES (?) RETURNING "team_member"."id"
      from team/views.py:12 in bulk_add
```

`bulk_create`, `bulk_update` and a queryset's `update()` are one query for all
the rows, so they pass.

Targets and `exclude=` go by the table written, not ones the write reads.
`exclude=AuditLog` allows a log entry for each row.

- **Update the same columns on each row.** `save(update_fields=...)` with
  different fields runs different SQL, which isn't a repeat.
- **Any loop counts, even one that doesn't grow with the rows,** such as one that
  always writes the same two settings, or a `bulk_create` split by `batch_size`.
  Leave out its table, or
  [compare two sizes](comparison.md#comparing-two-sizes).
- **SQLAlchemy on SQLite inserts row by row** when it needs the generated ids
  back, so one `flush()` of several new objects is flagged. On Postgres it's one
  `INSERT`.


## Pinning a known N+1

`assert_n_plus_one` says a block has an N+1, on any of its targets if you give
some. Pin one you haven't fixed yet, and the test tells you when it's gone:

```python
with assert_n_plus_one(Post):
    for user in User.objects.all():
        list(user.posts.all())
```

Once someone preloads the posts, it fails:

```
expected block to cause N+1 queries on 'shop_post', but no query repeated
The N+1 looks fixed: assert_no_n_plus_one would keep it that way
  - SELECT "shop_user"."id", "shop_user"."name" FROM "shop_user"  (shop_user)
      from tests/test_users.py:13 in test_users_pinned
  - SELECT "shop_post"."id", "shop_post"."user_id", "shop_post"."title" FROM "shop_post" WHERE "shop_post"."user_id" IN (%s, %s)  [1, 2]  (shop_post)
      from tests/test_users.py:13 in test_users_pinned
```


## Requests and tasks

An N+1 repeats within one unit of work. Each Django request is one, from the
handler to the last chunk of a streaming response, and so is each Celery task
when Celery is installed. So a once-per-page query on two page loads isn't an
N+1, while an N+1 inside one page is still caught. That holds for a live
server's requests too, on its own thread.

Other frameworks' requests aren't kept apart, so put one request in each block.
Queries outside any request or task group together: a loop in the test, or a
fan-out over threads.
