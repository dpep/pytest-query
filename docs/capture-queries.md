# capture_queries

[README](../README.md) · [assertions](assertions.md) · [assert_no_n_plus_one](n-plus-one.md) · [capture_queries](capture-queries.md) · [comparison](comparison.md)

For assertions the others don't cover, `capture_queries` returns the block's
queries. Every assertion also returns them from `with ... as`:

```python
with capture_queries() as queries:
    checkout(user)

assert queries.tables == ["shop_user", "shop_order", "shop_payment"]
assert len(queries.writes.touching(Order)) == 2
assert queries[-1].sql.startswith("UPDATE")
assert queries[0].source == "shop/checkout.py:5 in checkout"
```

[Ignored queries](../README.md#ignored-queries) are left out.

`Queries` is a sequence of `Query`, and its narrowing methods return another
`Queries`, so they chain.

| member | returns |
|---|---|
| `tables` | every table touched, in first-seen order; after `writes`, the tables written |
| `reads`, `writes` | SELECTs; INSERTs, UPDATEs and DELETEs |
| `touching(target)` | queries on a table or model; after `writes`, writes to it |
| `matching(pattern)` | queries whose SQL matches a compiled regex or contains a str |
| `n_plus_ones()` | a `Queries` per [N+1](n-plus-one.md) |

Each `Query` has:

- `sql`, `sql_without_comments` and `params`
- `operation`: `"select"`, `"insert"`, `"update"`, `"delete"` or `"other"`
- `tables`, and `write_tables` (the tables it writes)
- `fingerprint`: the SQL with values replaced by `?`
- `backtrace`: the lines of your code that ran it, nearest first, relative to
  the project root; `source` is its first line
- `is_read` and `is_write`
- `database`: the Django alias or SQLAlchemy database it ran on
- `thread`: the id of the thread that made it


## Snapshots

A fingerprint holds still between runs, since ids and other values become `?`.
That makes a block's fingerprints a good snapshot, here with
[syrupy](https://github.com/syrupy-project/syrupy)'s `snapshot` fixture:

```python
def test_checkout_sql(user, snapshot):
    with capture_queries() as queries:
        checkout(user)

    assert [q.fingerprint for q in queries] == snapshot
```

Run `pytest --snapshot-update` to write the snapshot, and again whenever the SQL
changes on purpose. A diff in review then shows exactly which queries changed.
