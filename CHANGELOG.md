# Changelog

## Unreleased

First release: a Python port of rspec-query for Django and SQLAlchemy.

- `assert_queries`, `assert_no_queries`, `assert_only_queries`, `assert_writes`,
  `assert_no_writes`, `assert_n_plus_one` and `assert_no_n_plus_one`, as context
  managers and decorators
- `capture_queries`, returning the block's queries for custom assertions
- the SQL reader from rspec-query, plus Django's `%s` placeholders
