# Changelog

## Unreleased

- A `matching=` str that matches nothing is refused if only case, quotes,
  spacing or a misspelled keyword keep it from matching a query the block made,
  such as `"for update"` or `"UPDTE"`. A negative assertion that passed because of
  one now raises a `ValueError` that shows the query's text.
- `assert_only_queries` and `assert_only_writes` take `matching=`, to judge only
  the queries that match: `assert_only_queries(Account, matching="FOR UPDATE")`
  checks that only accounts are locked.
- A failure over queries the block shouldn't have made lists only those, and
  counts the rest: `... and 113 other queries (add -vv to list them)`. Counts that
  come up short still list every query.
- `assert_no_n_plus_one(writes=True)` also fails on a repeated write, such as a
  `save()` for each row of a bulk endpoint. It can replace a test that compares
  query counts at two sizes. `queries.writes.n_plus_ones` lists them.
- An N+1 that a library ran, such as a serializer loading a relation, shows the
  library's line above yours.
- A total that comes up short says how many savepoint statements weren't counted.
  Django's `assertNumQueries` counts them, so a number carried over from it can
  be too high; the comparison guide has a section on migrating.
- A Django model's field is a target: `assert_no_queries(User.signature_html)`
  checks that a deferred column is never loaded. It matches that column of that
  table only, so it can replace a regex on the column's name.
- Postgres is tested in CI, with psycopg and asyncpg. Rows written with psycopg's
  `cursor.copy()` aren't counted; the assertions guide now says so.
- The same read made by two different lines of library code is no longer an N+1,
  such as the two counts on every Django admin changelist. Drop any `exclude=`
  you added for those. An `assert_n_plus_one` that pinned one now fails; remove it.

## 0.1.1 (2026-12-21)

- Per-target counts can be keywords, by table name:
  `assert_only_queries(users=1, orders=2)`.

## 0.1.0 (2026-12-21)

First release: assertions on the SQL a block runs, for Django and SQLAlchemy.

- Check which tables a block queries or writes, and how often: at least these,
  only these, or none of these (`assert_queries`, `assert_only_queries`,
  `assert_no_queries`, and the same three for writes).
- Catch N+1s with `assert_no_n_plus_one`, or pin a known one with
  `assert_n_plus_one`.
- Get a block's queries with `capture_queries`, for custom assertions and
  snapshots.
- Every assertion is a context manager and a decorator, for sync and async code.
- Failures list each query with its params, tables and the line of your code that
  ran it.
- Leave out app noise with `ignore_queries`: a pytest option, a marker, a context
  manager and a decorator.
