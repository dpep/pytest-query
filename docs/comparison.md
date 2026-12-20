# Compared with other libraries

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

pytest-query builds on a lot of good work.

- **`assertNumQueries`, pytest-django's `django_assert_num_queries` and
  `django_assert_max_num_queries`** count every query on one database.
  `assert_queries(exactly=n)` and `assert_queries(at_most=n)` do the same across
  every database, and the failure says which line made each query.
- **django-assert-model-queries** counts queries per model. Here a target can
  be a model, a table or a pattern, and `assert_only_queries` and
  `assert_writes` cover the cases a count can't.
- **django-zeal and nplusone** detect N+1s by hooking the ORM's lazy loading,
  usually turned on for the whole test run. zeal catches lazy relations and
  `.only()` and `.defer()` fields loaded in a loop, as `assert_no_n_plus_one`
  does. Because `assert_no_n_plus_one` reads the SQL instead, it also catches
  loops that call `count()`, `exists()` or raw SQL for each row, which zeal
  doesn't, and it goes on the block you care about. nplusone also flags unused
  eager loads, which this doesn't.

The zeal comparison is from running both on the same loops with django-zeal
2.3.0, as of 2026-12-20.
