# Compared with other libraries

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

- **`assertNumQueries`, pytest-django's `django_assert_num_queries` and
  `django_assert_max_num_queries`** count every query on one database.
  `assert_queries(exactly=n)` and `assert_queries(at_most=n)` do the same across
  every database, and the failure says which line made each query.
- **django-assert-model-queries** checks an exact count per model and, by
  default, fails on a model you didn't list, as `assert_only_queries` does. Here
  a target can also be a table or a pattern, a count can be a range or left out,
  and writes can be checked apart from reads.
- **django-zeal and nplusone** detect N+1s by hooking the ORM's lazy loading,
  usually for the whole test run. `assert_no_n_plus_one` goes on the block you
  care about. Like zeal, it catches relations and `.only()` and `.defer()` fields
  loaded in a loop. Because it reads the SQL, it also catches loops that call
  `count()`, `exists()` or raw SQL for each row, which zeal doesn't. nplusone also
  flags unused eager loads, which pytest-query doesn't.

The zeal comparison is from running both on the same loops with django-zeal
2.3.0, as of 2026-12-20.
