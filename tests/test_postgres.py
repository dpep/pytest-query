"""SQL and drivers only Postgres has. Runs with TEST_DB=postgres."""

import asyncio

import pytest
from django.db import connection
from sqlalchemy import ForeignKey, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

from pytest_query import (
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_only_queries,
    assert_only_writes,
    assert_queries,
    capture_queries,
)
from tests.django_app.models import User

pytestmark = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs TEST_DB=postgres")


class Base(DeclarativeBase):
    pass


class Shelf(Base):
    __tablename__ = "pg_shelves"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str]
    items: Mapped[list["Item"]] = relationship()


class Item(Base):
    __tablename__ = "pg_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    shelf_id: Mapped[int] = mapped_column(ForeignKey("pg_shelves.id"))


@pytest.mark.django_db
def test_bulk_create():
    with assert_only_writes({User: 1}):  # an INSERT ... SELECT FROM UNNEST, on Django 5.2+
        User.objects.bulk_create([User(name="ada"), User(name="bob")])


@pytest.mark.django_db
def test_server_side_cursor():
    User.objects.create(name="ada")
    with assert_only_queries({User: 1}):
        assert len(list(User.objects.iterator())) == 1


@pytest.mark.django_db
def test_the_only_row_locks():
    user = User.objects.create(name="ada")
    with assert_only_queries(User, matching="FOR UPDATE"):
        User.objects.select_for_update().get()
        user.posts.count()
    with (
        pytest.raises(AssertionError, match=r"posts: 1 \(not listed\)"),
        assert_only_queries(User, matching="FOR UPDATE"),
    ):
        User.objects.select_for_update().get()
        list(user.posts.select_for_update())


@pytest.mark.django_db
def test_composed_sql():
    from psycopg import sql

    query = sql.SQL("SELECT * FROM {} WHERE name = {}").format(sql.Identifier("users"), sql.Literal("ada"))
    with assert_queries(User, exactly=1) as queries, connection.cursor() as cursor:
        cursor.execute(query)
    assert queries[0].sql == """SELECT * FROM "users" WHERE name = 'ada'"""


# The SQLAlchemy tests create their tables in a transaction that's rolled back.


def test_sqlalchemy_psycopg():
    engine = create_engine("postgresql+psycopg://")
    with engine.connect() as conn, Session(conn) as session:
        Base.metadata.create_all(conn)
        # many rows, in one INSERT ... SELECT FROM (VALUES ...)
        with assert_only_writes({Shelf: 1, Item: 1}), assert_no_n_plus_one(writes=True):
            session.add_all([Shelf(label="a", items=[Item(), Item()]), Shelf(label="b", items=[Item()])])
            session.flush()
        session.expunge_all()
        with assert_n_plus_one(Item):
            for shelf in session.scalars(select(Shelf)).all():
                list(shelf.items)
    engine.dispose()


def test_sqlalchemy_asyncpg():
    from sqlalchemy.ext.asyncio import create_async_engine

    async def run():
        engine = create_async_engine("postgresql+asyncpg://")
        async with engine.connect() as conn:
            await conn.run_sync(Base.metadata.create_all)
            with capture_queries() as queries:
                await conn.execute(select(Shelf).where(Shelf.label == "a"))
        await engine.dispose()
        return queries

    queries = asyncio.run(run())
    assert queries.tables == ["pg_shelves"]
    assert queries[0].call_site.startswith("tests/test_postgres.py:")
