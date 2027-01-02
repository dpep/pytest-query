# Compared with other libraries

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

- **`assertNumQueries`, pytest-django's `django_assert_num_queries` and
  `django_assert_max_num_queries`** count every query on one database.
  `assert_queries(exactly=n)` and `assert_queries(at_most=n)` do the same across
  every database, leaving out transaction statements, and the failure says which
  line made each query. See [migrating](#migrating-from-assertnumqueries).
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


## Migrating from assertNumQueries

| from | to |
|---|---|
| `self.assertNumQueries(n)`, `django_assert_num_queries(n)` | `assert_queries(exactly=n)` |
| `django_assert_max_num_queries(n)` | `assert_queries(at_most=n)` |

**Expect lower counts where the code uses `transaction.atomic()`.** Django counts
savepoint statements, and pytest-query doesn't. Inside a test's own transaction,
each `atomic()` block is a savepoint, which takes two statements: `SAVEPOINT` and
`RELEASE SAVEPOINT`. So 16 queries with two `atomic()` blocks become 12. A
failure says how many it left out:

```
expected block to query the database exactly 16 times, but it made 12 queries
4 savepoint statements not counted
```

If the two numbers add up to the old count, use the new one. An `at_most` keeps
passing, but is looser by that many until you lower it.

In a `TransactionTestCase` or `django_db(transaction=True)` test, Django also
counts `BEGIN` and `COMMIT`. pytest-query leaves those out too, and the failure
doesn't mention them.

A count can go up instead: queries on other databases and threads count here.


## Comparing two sizes

A test that compares the query count for one row against several is checking
that nothing runs per row. `assert_no_n_plus_one(writes=True)` checks that in one
run, and shows the line that repeats:

```python
with assert_no_n_plus_one(writes=True):
    post(ids[:4])
```

Where code repeats a query a fixed number of times, keep comparing counts:

```python
with capture_queries() as one:
    post(ids[:1])
with capture_queries() as four:
    post(ids[1:5])
assert len(one) == len(four)
```

Give each run its own rows, and run the code once beforehand if it fills a cache,
such as Django's for content types.
