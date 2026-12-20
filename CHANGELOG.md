# Changelog

## Unreleased

First release: a Python port of rspec-query for Django and SQLAlchemy.

- `assert_queries`, `assert_no_queries`, `assert_only_queries`, `assert_writes`,
  `assert_no_writes`, `assert_n_plus_one` and `assert_no_n_plus_one`, as context
  managers and decorators
- `capture_queries`, returning the block's queries for custom assertions
- the SQL reader from rspec-query, plus Django's `%s` placeholders
- decorating functions, coroutine functions, generators, async generators,
  yield fixtures, classmethods and staticmethods; each call is its own block
- a table name that looks like a typo of a known table is refused, with a
  guess; a compiled regex targets an unlisted table anyway
- failures and refusals point at your line; `--full-trace` shows the library's
  frames
- queries to ignore, as regexes: the `query_ignore` ini option for the run, the
  `query_ignore` marker for a test, and `ignoring()` for a block
- call sites for Django's async ORM and async views, and SQLAlchemy's asyncio
