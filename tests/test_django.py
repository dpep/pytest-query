import asyncio
import contextlib
import re
import threading
from types import MappingProxyType

import pytest
from asgiref.sync import sync_to_async
from django.core.paginator import Paginator
from django.db import connection, connections, transaction

from pytest_query import (
    Queries,
    Query,
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_no_queries,
    assert_no_writes,
    assert_only_queries,
    assert_only_writes,
    assert_queries,
    assert_writes,
    capture_queries,
    formatter,
    ignore_queries,
)
from tests.django_app.models import Admin, Order, Payment, Post, Report, Timestamped, User, checkout

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return User.objects.create(name="ada")


@pytest.fixture
def users():
    rows = [User.objects.create(name=name) for name in ("ada", "bob", "cy")]
    for u in rows:
        Post.objects.create(user=u, title="hello")
    return rows


def run_async(coro):
    """asyncio.run, closing the connection the async ORM's worker thread would
    otherwise hold open on the test database."""

    async def run():
        try:
            return await coro
        finally:
            await sync_to_async(connections.close_all)()

    return asyncio.run(run())


def fails(message=None):
    """Asserts the block raises AssertionError, matching message as a regex."""
    return pytest.raises(AssertionError, match=message)


# --- assert_queries -------------------------------------------------------


def test_any_query(user):
    with assert_queries():
        User.objects.first()

    with fails(r"expected block to query the database, but no queries were made"), assert_queries():
        pass


def test_no_queries(user):
    with assert_no_queries():
        user.name  # noqa: B018

    with fails(r"expected block not to query the database, but it made 1 query\n  \* SELECT"), assert_no_queries():
        User.objects.first()


def test_targets_are_tables_models_or_patterns(user):
    with assert_queries("users"):
        User.objects.first()
    with assert_queries(User, exactly=1):
        User.objects.first()
    with assert_queries(re.compile(r"LIMIT 1\b")):
        User.objects.first()
    with assert_no_queries("orders", Payment):
        User.objects.first()


def test_counts(user):
    with assert_queries(exactly=4):
        checkout(user)
    with assert_queries(at_most=5):
        checkout(user)
    with assert_queries(at_least=2):
        checkout(user)
    with assert_queries(at_least=3, at_most=4), assert_queries({"orders": (None, 2), "users": (1, 3)}):
        checkout(user)
    with assert_queries(Order, exactly=2):
        checkout(user)
    with assert_queries({"users": 1, Order: 2, "payments": (1, None)}):
        checkout(user)
    with assert_queries(MappingProxyType({"users": 1, Order: 2})):
        checkout(user)

    with fails(r"to query the database between 1 and 3 times, but it made 4 queries"):  # noqa: SIM117
        with assert_queries(at_least=1, at_most=3):
            checkout(user)
    with (
        fails(r"expected block to query 'orders' exactly 1 time, but it queried 'orders' 2 times"),
        assert_queries(Order, exactly=1),
    ):
        checkout(user)


def test_several_targets_get_a_summary(user):
    message = (
        r"expected block to query 'users' exactly 1 time and 'orders' exactly 1 time\n"
        r"  users: 1 \(ok\)\n"
        r"  orders: 2 \(expected exactly 1 time\)\n"
        r"  [-*] "
    )
    with fails(message), assert_queries({"users": 1, "orders": 1}):
        checkout(user)


def test_matching_narrows_before_counting(user):
    with assert_queries("orders", matching="UPDATE", exactly=1):
        checkout(user)
    with assert_queries(matching=re.compile("^INSERT"), exactly=2):
        checkout(user)


def test_a_join_counts_for_each_table(user):
    with assert_queries({"posts": 1, "users": 1}):
        list(Post.objects.filter(user__name="ada"))


# --- assert_only_queries --------------------------------------------------


def test_only_queries(user):
    with assert_only_queries("users", "orders", "payments"):
        checkout(user)
    with assert_only_queries({"users": 1, "orders": 2, "payments": 1}):
        checkout(user)
    with assert_only_queries("users", Order, re.compile('"payments"')):
        checkout(user)
    with assert_only_queries("users", "orders", {"payments": (0, None), "posts": (0, None)}):
        checkout(user)


def test_only_queries_lists_what_was_not_listed(user):
    message = (
        r"expected block to only query 'users' and 'orders'\n"
        r"  users: 1 \(ok\)\n"
        r"  orders: 2 \(ok\)\n"
        r"  payments: 1 \(not listed\)\n"
    )
    with fails(message) as failure, assert_only_queries("users", "orders"):
        checkout(user)
    assert '* INSERT INTO "payments"' in str(failure.value)


# --- writes ---------------------------------------------------------------


def test_writes(user):
    with assert_no_writes():
        list(User.objects.all())
    with assert_writes({"orders": 2, "payments": 1}):
        checkout(user)
    with assert_no_writes("users"):
        checkout(user)

    with fails(r"expected block not to write to 'payments', but 1 of 4 queries did"), assert_no_writes("payments"):
        checkout(user)


def test_a_write_counts_only_the_table_it_writes(user):
    with assert_writes("orders", exactly=1), assert_no_writes("users"):
        Order.objects.filter(user__name="ada").update(total=0)


def test_only_narrowed_by_matching_judges_only_what_matches(user):
    with assert_only_queries(Order, matching="UPDATE"), assert_only_writes({Order: 1}, matching="UPDATE"):
        checkout(user)  # which also inserts a payment

    message = (
        r"expected block to only query 'orders', counting queries matching 'INSERT'\n"
        r"  orders: 1 \(ok\)\n"
        r"  payments: 1 \(not listed\)\n"
    )
    with fails(message), assert_only_queries(Order, matching="INSERT"):
        checkout(user)
    with fails(r"  orders: 0 \(expected at least 1 time\)\n"), assert_only_queries(Order, matching="FOR SHARE"):
        checkout(user)


def test_only_writes(user):
    with assert_only_writes(Order, "payments"):  # and reads users
        checkout(user)
    with assert_only_writes({Order: 2, re.compile("payments"): 1}, {"posts": (0, None)}):
        checkout(user)

    message = (
        r"expected block to only write to 'orders'\n"
        r"  orders: 2 \(ok\)\n"
        r"  payments: 1 \(not listed\)\n"
        r"  [-*] "
    )
    with fails(message) as failure, assert_only_writes("orders"):
        checkout(user)
    assert '* INSERT INTO "payments"' in str(failure.value)

    with fails(r"  posts: 0 \(expected at least 1 time\)"), assert_only_writes("orders", "payments", "posts"):
        checkout(user)


def test_only_writes_judges_a_write_by_the_table_it_writes(user):
    copy = "INSERT INTO payments (order_id, amount) SELECT id, total FROM orders"
    with assert_only_writes("payments"), connection.cursor() as cursor:
        cursor.execute(copy)
    with (
        fails(r"  orders: 0 \(expected at least 1 time\)\n  payments: 1 \(not listed\)\n"),
        assert_only_writes("orders"),
        connection.cursor() as cursor,
    ):
        cursor.execute(copy)


# --- listing --------------------------------------------------------------


@pytest.mark.parametrize(
    ("verbosity", "ending"),
    [(0, r"  \.\.\. and 3 other queries \(add -vv to list them\)"), (-1, r".*\(add -vvv .*"), (1, r".*\(add -v .*")],
)
def test_a_surplus_lists_only_the_queries_at_fault(user, monkeypatch, verbosity, ending):
    monkeypatch.setattr(formatter, "verbosity", verbosity)
    message = rf"but 1 of 4 queries did\n  \* INSERT INTO \"payments\".*\n      from .*\n{ending}\Z"
    with fails(message), assert_no_writes(Payment):
        checkout(user)
    with fails(rf"payments: 1 \(not listed\)\n  \* INSERT.*\n.*\n{ending}\Z"), assert_only_queries(User, Order):
        checkout(user)
    with fails(r"(?s)2 times\n  \* INSERT.*  \* UPDATE.* and 2 other queries"), assert_queries(Order, exactly=1):
        checkout(user)


@pytest.mark.parametrize("verbosity", [2, None])  # None: not under pytest, so there's no flag to add
def test_a_surplus_lists_every_query_when_verbose(user, monkeypatch, verbosity):
    monkeypatch.setattr(formatter, "verbosity", verbosity)
    with fails(r"(?s)4 queries did\n  - SELECT.*  \* INSERT INTO \"payments\"") as failure, assert_no_writes(Payment):
        checkout(user)
    assert str(failure.value).count("\n      from ") == 4


def test_a_shortfall_lists_every_query(user, monkeypatch):
    # the query that should have matched may be one that didn't
    monkeypatch.setattr(formatter, "verbosity", 0)
    for assertion in (assert_queries(Payment, exactly=2), assert_queries({Payment: 2, Order: 1}), assert_writes(Post)):
        with fails(r"\n  - SELECT") as failure, assertion:
            checkout(user)
        assert str(failure.value).count("\n      from ") == 4


# --- N+1 ------------------------------------------------------------------


def test_n_plus_one_in_a_loop(users):
    with assert_n_plus_one(Post):
        for u in User.objects.all():
            list(u.posts.all())

    with assert_no_n_plus_one():
        for u in User.objects.prefetch_related("posts"):
            list(u.posts.all())


def test_n_plus_one_message(users):
    message = r"expected block not to cause N\+1 queries, but found 1:\n  3x SELECT .* FROM \"posts\""
    with fails(message) as failure, assert_no_n_plus_one():
        for u in User.objects.all():
            list(u.posts.all())
    assert str(failure.value).count("tests/test_django.py:") == 1
    assert "from tests/test_django.py:" in str(failure.value)


def test_n_plus_one_in_a_request(client, users):
    with assert_n_plus_one("posts"):
        client.get("/users")
    with assert_no_n_plus_one():
        client.get("/users?preload=1")


def test_each_request_is_its_own_run(client, users):
    # the same view twice makes the same query from the same stack, once per request
    with assert_no_n_plus_one(), assert_queries("users", exactly=2):
        for _ in range(2):
            client.get(f"/users/{users[0].pk}")


def test_a_read_repeated_by_different_library_code_is_not_an_n_plus_one(users):
    rows = User.objects.order_by("id")
    with assert_no_n_plus_one(), assert_queries(User, exactly=2):
        assert Paginator(rows, 10).count == rows.count()


def test_n_plus_one_through_library_code_shows_its_line_then_yours(users):
    shown = r"  3x SELECT .*\n      from django/core/paginator\.py:\d+ in count\n           tests/test_django\.py:\d+ in test_"
    with fails(shown), assert_no_n_plus_one():
        for u in users:
            assert Paginator(u.posts.order_by("id"), 10).count == 1


def test_n_plus_one_narrowing(users):
    with assert_no_n_plus_one("orders"), assert_no_n_plus_one(exclude=Post), assert_no_n_plus_one(matching="zzz"):
        for u in User.objects.all():
            list(u.posts.all())

    with fails(r"N\+1 queries on 'orders' or 'posts', but found 1:"), assert_no_n_plus_one("orders", Post):
        for u in User.objects.all():
            list(u.posts.all())

    excluded = r"expected block not to cause N\+1 queries on 'posts' \(excluding those on 'users'\), but found 1:"
    with fails(excluded), assert_no_n_plus_one("posts", exclude="users"):
        for u in User.objects.all():
            list(u.posts.all())


def test_no_repeats_explained(users):
    fixed = r"but no query repeated\nThe N\+1 looks fixed: assert_no_n_plus_one would keep it that way\n  - SELECT"
    with fails(fixed), assert_n_plus_one():
        list(User.objects.all())

    with fails(r"but 2 identical queries came from different call stacks"), assert_n_plus_one():
        User.objects.filter(pk=1).first()
        User.objects.filter(pk=1).first()


def test_repeated_writes(users):
    def rename():
        for post in Post.objects.all():
            post.title = "bye"
            post.save()

    with assert_no_n_plus_one():  # writes don't count unless asked for
        rename()
    message = (
        r"not to cause N\+1 reads or writes, but found 1:\n  3x UPDATE \"posts\".*\n      from tests/test_django\.py:"
    )
    with fails(message), assert_no_n_plus_one(writes=True):
        rename()
    with fails(r"found 1:\n  3x SELECT"), assert_no_n_plus_one(writes=True):  # reads still do
        for u in users:
            list(u.posts.all())


def test_bulk_writes_are_not_repeated_writes(users):
    with assert_no_n_plus_one(writes=True):
        posts = Post.objects.bulk_create([Post(user=u, title="new") for u in users])
        for n, post in enumerate(posts):
            post.title = str(n)
        Post.objects.bulk_update(posts, ["title"])
        Post.objects.update(title="same")
        User.objects.all().delete()


def test_repeated_writes_narrow_by_the_table_written(users):
    def publish():
        for u in users:  # each UPDATE reads users
            Post.objects.filter(user__name=u.name).update(title="bye")

    with assert_no_n_plus_one(User, writes=True), assert_no_n_plus_one(exclude=Post, writes=True):
        publish()
    with fails(r"N\+1 reads or writes on 'posts'"), assert_no_n_plus_one(Post, exclude=User, writes=True):
        publish()


# --- capture_queries ------------------------------------------------------


def test_capture_queries(user):
    with capture_queries() as queries:
        checkout(user)

    assert len(queries) == 4
    assert queries.tables == ["users", "orders", "payments"]
    assert queries.writes.tables == ["orders", "payments"]
    assert len(queries.writes.touching(Order)) == 2
    assert len(queries.reads) == 1
    assert queries[0].operation == "select"
    assert queries[0].database == "default"
    assert queries[0].call_site.startswith("tests/django_app/models.py:")
    assert queries[1].fingerprint.startswith('INSERT INTO "orders"')


def test_assertions_return_the_queries(user):
    with assert_queries() as queries:
        checkout(user)
    assert len(queries.touching("payments")) == 1


def test_transactions_are_ignored(user):
    with assert_queries(exactly=2), transaction.atomic():
        with transaction.atomic():  # a savepoint
            User.objects.create(name="x")
        User.objects.create(name="y")


def test_a_total_that_comes_up_short_says_how_many_savepoint_statements_django_would_count(
    user, django_assert_num_queries
):
    def work():
        with transaction.atomic():
            User.objects.first()
        with contextlib.suppress(ZeroDivisionError), transaction.atomic():
            1 / 0  # noqa: B018

    with django_assert_num_queries(6):
        work()
    with fails(r"but it made 1 query\n5 savepoint statements not counted\n  \* SELECT"), assert_queries(exactly=6):
        work()

    for assertion in (assert_queries(exactly=0), assert_queries("orders"), assert_writes(exactly=1)):
        with fails() as failure, assertion:
            work()
        assert "savepoint" not in str(failure.value)


@pytest.mark.ignore_queries(r'FROM "users"')
def test_ignore_marker(user):
    with assert_no_queries():
        User.objects.first()


def test_ignore_queries(user):
    with ignore_queries(re.compile("payments")), assert_only_queries("users", "orders"):
        checkout(user)


def test_a_failure_with_too_few_queries_says_how_many_were_ignored(users):
    user = users[0]
    pattern = re.compile("payments")
    with ignore_queries("users", pattern):
        with (
            fails(r"to query the database, but no queries were made\n1 query ignored by 'users'\Z"),
            assert_queries(),
        ):
            User.objects.first()
        with (
            fails(r"0 times\n1 query ignored by 'users', 1 by re.compile\('payments'\)\n  - INSERT"),
            assert_queries("payments"),
        ):
            checkout(user)
        with fails(r"  orders: 2 \(ok\)\n1 query ignored by 'users', "), assert_queries("payments", "orders"):
            checkout(user)
        with fails(r"no queries were made\n4 queries ignored by 'users'"), assert_n_plus_one():
            for name in "abcd":
                User.objects.filter(name=name).first()

        too_many = (assert_queries(exactly=1), assert_no_queries(), assert_only_queries("orders", exactly=1))
        for assertion in too_many:
            with pytest.raises(AssertionError) as failure, assertion:
                checkout(user)
            assert "ignored" not in str(failure.value)


def test_raw_sql(user):
    with assert_queries("users", exactly=1), connection.cursor() as cursor:
        cursor.execute("SELECT name FROM users WHERE id = %s", [user.pk])


def test_composed_sql_is_rendered_against_the_cursor(user):
    class Composed:  # the shape of psycopg's sql.Composable
        def as_string(self, context):
            assert context is cursor.cursor
            return "UPDATE users SET name = 'x'"

    with capture_queries() as queries, connection.cursor() as cursor, pytest.raises(TypeError):
        cursor.execute(Composed())  # SQLite can't run it, but it's recorded first
    assert queries[0].sql == "UPDATE users SET name = 'x'"
    assert queries[0].is_write


def test_bulk_create_and_executemany(user):
    with assert_writes("posts", exactly=1):
        Post.objects.bulk_create([Post(user=user, title=str(i)) for i in range(3)])
    with assert_writes("posts", exactly=1) as queries, connection.cursor() as cursor:
        cursor.executemany("INSERT INTO posts (user_id, title) VALUES (%s, %s)", [(user.pk, "a"), (user.pk, "b")])
    assert "[2 rows]" in repr(queries)


def test_other_threads_are_captured_and_marked(user):
    def work():
        with connection.cursor() as cursor:  # this thread's own connection
            cursor.execute("SELECT 1")
        connection.close()

    with capture_queries() as queries:
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
    assert len(queries) == 1
    assert "(other thread)" in repr(queries)


# --- usage ----------------------------------------------------------------


def test_exceptions_propagate(user):
    with pytest.raises(ZeroDivisionError), assert_no_queries():
        User.objects.first()
        1 / 0  # noqa: B018


@assert_queries("users", exactly=1)
def test_as_a_decorator(db):
    User.objects.first()


# --- refusals -------------------------------------------------------------


def test_refusals():
    with pytest.raises(ValueError, match=r"Timestamped is abstract"):
        assert_queries(Timestamped)
    with pytest.raises(ValueError, match=r"Admin is a proxy for User .* target User or 'users' instead"):
        assert_queries(Admin)
    message = (
        r"a count applies to one target; to count the block's queries in total, add assert_queries\(exactly=4\); "
        r"to count each target, use a dict: assert_only_queries\(\{'users': 4, 'orders': 4\}\)"
    )
    with pytest.raises(ValueError, match=message):
        assert_only_queries("users", Order, exactly=4)
    with pytest.raises(ValueError, match=r"writes in total, add assert_writes\(at_least=1, at_most=3\); .*: \(1, 3\)"):
        assert_only_writes("users", Order, at_least=1, at_most=3)
    with pytest.raises(ValueError, match=r"in total, add assert_queries\(at_most=9\)\Z"):
        assert_queries({"users": 1}, at_most=9)
    with pytest.raises(TypeError, match=r"got 2; to count queries, use exactly=2"):
        assert_queries(2)
    with pytest.raises(TypeError, match=r"got 2\Z"):
        assert_no_queries(2)
    with pytest.raises(ValueError, match=r"exactly=1 can't be combined with at_least=1, at_most=2"):
        assert_queries(exactly=1, at_least=1, at_most=2)
    with pytest.raises(ValueError, match=r"at_least=5 is more than at_most=2"):
        assert_queries(at_least=5, at_most=2)
    with pytest.raises(ValueError, match=r"for a range, combine at_least and at_most"):
        assert_queries(exactly=(1, 2))
    with pytest.raises(ValueError, match=r"count for 'users' must be"):
        assert_queries({"users": -1})
    with pytest.raises(ValueError, match=r"'users' is listed more than once"):
        assert_queries("users", User)
    with pytest.raises(ValueError, match=r"'public.users' is listed more than once: 'users' matches the same table"):
        assert_queries({"users": 1, "public.users": 1})
    message = r"takes no counts: use assert_no_writes\('orders'\), or assert_writes\(\{'orders': 5\}\) to count"
    with pytest.raises(ValueError, match=message):
        assert_no_writes({Order: 5})
    with pytest.raises(ValueError, match=r"assert_no_queries takes no counts"):
        assert_no_queries({"users": 0})
    with pytest.raises(ValueError, match=r"needs at least one table"):
        assert_only_queries()
    with pytest.raises(ValueError, match=r"needs at least one table or pattern; use assert_no_writes\(\)"):
        assert_only_writes()
    with pytest.raises(ValueError, match=r"exclude needs at least one"):
        assert_no_n_plus_one(exclude=[])
    with pytest.raises(TypeError, match=r"expected a str or compiled regex"):
        assert_queries(matching=1)
    with pytest.raises(TypeError, match=r"expected a table name or model"):
        assert_queries(42)


class _PaymentsElsewhere:
    def db_for_read(self, model, **hints):
        return "other" if model is Payment else None

    db_for_write = db_for_read


def test_a_model_on_another_database_says_which_it_looked_at(settings, user):
    settings.DATABASE_ROUTERS = [_PaymentsElsewhere()]
    with fails(r"it queried 'payments' 0 times on other \(1 on default\)"), assert_queries(Payment):
        list(Payment.objects.using("default").all())
    with (
        fails(r"it made 0 matching queries on 'payments' on other \(1 on default\)"),
        assert_queries(Payment, matching="SELECT"),
    ):
        list(Payment.objects.using("default").all())
    with fails(r"  payments: 0 \(expected at least 1 time; 1 on default\)"), assert_queries(Payment, User):
        list(Payment.objects.using("default").all())
        User.objects.first()


def test_a_request_is_one_run_however_it_ends(client, user):
    with capture_queries() as queries:
        client.get("/stray_finish")
        unread = client.get(f"/stream?pk={user.pk}")
        for _ in range(2):
            b"".join(client.get(f"/stream?pk={user.pk}").streaming_content)
        User.objects.first()
    first, second, *streams, outside = queries
    assert first._run == second._run is not None
    assert len({q._run for q in streams}) == 2  # each request its own run
    assert outside._run is None  # nothing leaked from the unread stream
    unread.close()


@pytest.mark.django_db(transaction=True)
def test_async_client_and_async_orm_queries_run_on_another_thread(async_client):
    user = User.objects.create(name="ada")
    with capture_queries() as queries:
        run_async(async_client.get(f"/users/{user.pk}"))
        run_async(User.objects.afirst())
    assert len(queries) == 2
    assert all(q.thread != threading.get_ident() for q in queries)


@pytest.mark.django_db(transaction=True)
def test_an_async_stream_is_read_in_its_request(async_client):
    user = User.objects.create(name="ada")

    async def read():
        response = await async_client.get(f"/astream?pk={user.pk}")
        return b"".join([chunk async for chunk in response.streaming_content])

    with capture_queries() as queries:
        assert run_async(read()) == b"ada"
    assert queries[0]._run is not None


@pytest.mark.django_db(transaction=True)
def test_async_queries_keep_the_call_site_that_awaited_them(async_client):
    user = User.objects.create(name="ada")

    async def load():
        with assert_no_n_plus_one(), capture_queries() as queries:
            await User.objects.aget(name="ada")
            await User.objects.aget(name="ada")  # another line: not an N+1
            await async_client.get(f"/users/{user.pk}")
        return queries

    orm, _, view = run_async(load())
    assert re.fullmatch(r"tests/test_django\.py:\d+ in load", orm.call_site)
    assert view.stack[0].startswith("tests/django_app/urls.py:")
    assert any(re.fullmatch(r"tests/test_django\.py:\d+ in load", frame) for frame in view.stack)


def test_known_tables_are_the_models_tables_not_the_databases():
    from pytest_query.backends import django

    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE raw_things (id int)")
    known = django.known_tables()
    assert {"users", "posts", "posts_tags", "django_content_type"} <= known  # an M2M's table too
    assert "raw_things" not in known


def test_no_models_are_known_until_django_loads_them(monkeypatch):
    from django.apps import apps

    monkeypatch.setattr(apps, "models_ready", False)
    monkeypatch.setattr(apps, "ready", False)
    apps.clear_cache()
    try:
        assert Queries().touching("ordres") == []
    finally:
        monkeypatch.undo()
        apps.clear_cache()


def test_a_model_in_another_schema_is_its_schema_qualified_table():
    from pytest_query.backends import django

    assert len(Queries([Query('SELECT * FROM "reporting"."orders"')]).touching(Report)) == 1
    assert "reporting.orders" in django.known_tables()


def test_a_table_name_target_adds_no_query_of_its_own(django_assert_num_queries):
    with django_assert_num_queries(1), assert_queries("users", exactly=1):
        User.objects.count()


def test_a_typo_of_a_real_table_is_refused(user):
    with (
        pytest.raises(ValueError, match=r"'ordres' names no model's table; did you mean 'orders'\?"),
        assert_no_queries("ordres"),
    ):
        pass
    with assert_no_queries("pg_class"):  # close to no table: passes
        list(User.objects.all())


@pytest.mark.parametrize("label", ["django_app.Order", "django_app.order", "Order"])
def test_a_models_label_or_class_name_is_refused(label, monkeypatch):
    monkeypatch.setattr("pytest_query.targets._guess", lambda *_: None)  # however unlike its table's name
    message = rf"'{label}' names a model, not a table; target the model, Order, or its table, 'orders'"
    with pytest.raises(ValueError, match=message), assert_no_queries(label):
        pass
    with pytest.raises(ValueError, match=message):
        Queries().touching(label)


def test_a_class_name_as_a_keyword_is_refused():
    with (
        pytest.raises(ValueError, match="'Order' names a model, not a table; target the model, Order, or its table"),
        assert_queries(Order=1),
    ):
        pass


def test_a_proxys_label_points_to_the_model_it_shares_a_table_with():
    with (
        pytest.raises(ValueError, match="target the model, User, or its table, 'users'"),
        assert_no_queries("django_app.Admin"),
    ):
        pass


def test_a_raw_table_may_share_a_models_name_in_another_case(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda: {"commerce_order"})
    with assert_no_queries("order"):
        pass


def test_a_table_named_like_a_model_is_allowed(monkeypatch):
    monkeypatch.setattr("pytest_query.backends.known_tables", lambda: {"Order"})
    with assert_no_queries("Order"):
        pass


def test_a_schema_qualified_table_is_not_a_label():
    with assert_no_queries("reporting.orders", "django_app.orders", "django_app.missing"):
        pass
