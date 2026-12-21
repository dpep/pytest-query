# Changelog

## Unreleased

First release: a Python port of rspec-query for Django and SQLAlchemy.

- `assert_queries`, `assert_only_queries` and `assert_writes`, and the
  `assert_no_queries` and `assert_no_writes` forms, check which tables a block
  queries or writes, and how often. A target is a model, a table name or a
  compiled regex; a count is `exactly`, `at_least`, `at_most`, `between`, or
  per target in a dict.
- `assert_no_n_plus_one` finds the same read repeated from one call stack, and
  `assert_n_plus_one` pins a known N+1 until it's fixed. Each Django request
  and Celery task is its own unit of work.
- `capture_queries` returns a block's queries, for custom assertions and
  snapshots.
- Every assertion is a context manager and a decorator, on functions, coroutine
  functions, generators, async generators, yield fixtures, classmethods and
  staticmethods.
- Failures list every query with its params, tables, database and call site; an
  N+1's lists each repeated query and its call stack. The traceback shows none
  of pytest-query's frames; `--full-trace` shows them. Async queries, from
  Django's async ORM and views or SQLAlchemy's asyncio, show the line that
  awaited them.
- A table name that looks like a typo of a model's table, or like SQL, is
  refused, with the fix.
- Queries to ignore: the `query_ignore` ini option for the run, the
  `query_ignore` marker for a test, and `ignoring()` for a block. A str is text
  the SQL contains and a compiled regex is searched, as in `matching=`.
- The SQL reader is rspec-query's, plus Django's `%s` placeholders.
