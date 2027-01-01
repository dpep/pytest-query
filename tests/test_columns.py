"""A Django model's field as a target: the queries that name its column."""

import re

import pytest
from django.db.models import Exists, OuterRef

from pytest_query import (
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_no_queries,
    assert_no_writes,
    assert_only_queries,
    assert_queries,
    sql,
)
from tests.django_app.models import Admin, Order, Post, Timestamped, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    user = User.objects.create(name="ada")
    Post.objects.create(user=user, title="hello")
    return user


@pytest.mark.parametrize("field", [User.name, User._meta.get_field("name"), Admin.name])
def test_a_deferred_column_is_not_read_until_it_is_used(user, field):
    with assert_no_queries(field):
        deferred = User.objects.defer("name").get()
    with assert_queries(field, exactly=1):
        assert deferred.name == "ada"


def test_a_failure_names_the_field(user):
    message = r"expected block not to query User\.name, but 1 of 2 queries did\n  - .*\n.*\n  \* SELECT"
    with pytest.raises(AssertionError, match=message), assert_no_queries(User.name):
        User.objects.count()
        User.objects.get()


def test_a_same_named_column_of_another_table_is_not_a_match(user):
    with assert_no_queries(User.id), assert_queries({Post.id: 1, Post.title: 1}):
        list(Post.objects.all())


def test_a_foreign_keys_column(user):
    with assert_queries(Post.user_id, exactly=1), assert_no_queries(Order.user_id):
        list(user.posts.all())


def test_orm_queries_with_aliases(user):
    def posts(**filters):
        return Exists(Post.objects.filter(user=OuterRef("pk"), **filters))

    # both subqueries call their table U0
    with assert_queries({Post.title: 1, Order.status: 1}), assert_no_queries(User.created, Order.total):
        orders = Exists(Order.objects.filter(user=OuterRef("pk"), status="new"))
        list(User.objects.filter(posts(title="hello") | orders).values("id"))
    with assert_no_queries(User.name):
        User.objects.count()  # COUNT(*) reads no column


def test_n_plus_ones_narrow_to_a_column():
    for name in ("ada", "bob"):
        Post.objects.create(user=User.objects.create(name=name), title="hi")
    with assert_n_plus_one(Post.title), assert_no_n_plus_one(User.name), assert_no_n_plus_one(exclude=Post.title):
        for user in User.objects.all():
            list(user.posts.all())


def test_refusals():
    with pytest.raises(ValueError, match=r"Post\.tags has no column of its own"):
        assert_no_queries(Post._meta.get_field("tags"))
    with pytest.raises(ValueError, match="Timestamped is abstract"):
        assert_no_queries(Timestamped.created)
    with pytest.raises(ValueError, match=r"User\.name is listed more than once"):
        assert_no_queries(User.name, Admin.name)
    for assertion in (assert_no_writes, assert_only_queries):
        message = rf"{assertion.__name__} takes tables, not columns, got User\.name; target 'users'"
        with pytest.raises(ValueError, match=message):
            assertion(User.name)
    with pytest.raises(ValueError, match=re.escape("use assert_no_queries(User.name), or")):
        assert_no_queries({User.name: 0})


@pytest.mark.parametrize(
    ("statement", "columns"),
    [
        ("SELECT u.name FROM users u", {("users", "name")}),
        ('SELECT "public"."users"."name" FROM "public"."users"', {("public.users", "name")}),
        ("SELECT users.name FROM public.users", {("public.users", "name")}),
        ("SELECT name FROM users JOIN posts USING (id)", {(t, c) for t in ("users", "posts") for c in ("name", "id")}),
        ("SELECT * FROM users", {("users", "*")}),
        ("SELECT p.id, u.* FROM users u, posts p", {("posts", "id"), ("users", "*")}),
        ("SELECT * FROM (SELECT id FROM users) s", {("users", "id")}),
        ("SELECT s.name FROM (SELECT * FROM users) s", {("users", "*")}),
        ("WITH s AS (SELECT id FROM users) SELECT x.name FROM s x", {("users", "id")}),
        ("SELECT COUNT(*), a * 2 FROM users", {("users", "a")}),
        ("SELECT p.title AS name FROM posts p", {("posts", "title")}),
        ("SELECT id FROM users ORDER BY id DESC NULLS LAST", {("users", "id")}),
        ("SELECT lower(name)::text FROM users", {("users", "name")}),
        (
            "SELECT 1 FROM posts p WHERE EXISTS (SELECT 1 FROM users u WHERE u.id = p.user_id)",
            {("users", "id"), ("posts", "user_id")},
        ),
        (
            "SELECT 1 FROM a WHERE x IN (SELECT t.b FROM posts t) OR x IN (SELECT t.c FROM users t)",
            {("a", "x"), ("posts", "b"), ("users", "c")},
        ),
        ("UPDATE users SET name = ? WHERE id = ?", {("users", "name"), ("users", "id")}),
        (
            "UPDATE users u JOIN posts p ON u.id = p.id SET u.name = 1",
            {("users", "id"), ("posts", "id"), ("users", "name")},
        ),
        ("INSERT INTO users (name) VALUES (?) RETURNING id", {("users", "name"), ("users", "id")}),
        ("INSERT INTO users (id) VALUES (?) RETURNING *", {("users", "id"), ("users", "*")}),
    ],
)
def test_the_columns_a_statement_names(statement, columns):
    found = sql.columns(statement)
    # a bare word may be syntax, such as DESC: harmless unless a column shares its name
    assert {(table, column) for table, column in found if not column.isupper()} == columns
