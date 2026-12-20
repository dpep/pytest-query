import asyncio
import re
import weakref

import pytest
from sqlalchemy import ForeignKey, String, create_engine, select, text, update
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, selectinload

from pytest_query import (
    assert_n_plus_one,
    assert_no_n_plus_one,
    assert_no_queries,
    assert_only_queries,
    assert_queries,
    assert_writes,
    capture_queries,
)


class Base(DeclarativeBase):
    pass


class Author(Base):
    __tablename__ = "authors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    kind: Mapped[str] = mapped_column(String(10), default="author")
    books: Mapped[list["Book"]] = relationship(back_populates="author")
    __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "author"}  # noqa: RUF012 - declarative idiom


class Editor(Author):  # single-table inheritance
    __mapper_args__ = {"polymorphic_identity": "editor"}  # noqa: RUF012 - declarative idiom


class Book(Base):
    __tablename__ = "books"
    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"))
    title: Mapped[str] = mapped_column(String(50))
    author: Mapped[Author] = relationship(back_populates="books")


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for name in ("ada", "bob", "cy"):
            session.add(Author(name=name, books=[Book(title="hello")]))
        session.commit()
        session.expunge_all()
        yield session


def test_tables_and_counts(session):
    with assert_queries(Author, exactly=1):
        session.scalars(select(Author)).all()
    with assert_queries(Book.__table__):
        session.scalars(select(Book)).all()
    with assert_no_queries():
        Author(name="x")


def test_only_and_writes(session):
    with assert_only_queries("authors"), assert_writes("authors", exactly=1):
        session.execute(update(Author).where(Author.name == "ada").values(name="z"))
        session.flush()


def test_n_plus_one(session):
    with assert_n_plus_one(on=Book):
        for author in session.scalars(select(Author)).all():
            list(author.books)

    session.expunge_all()
    with assert_no_n_plus_one():
        for author in session.scalars(select(Author).options(selectinload(Author.books))).all():
            list(author.books)


def test_capture(session):
    with capture_queries() as queries:
        session.execute(text("SELECT id FROM books WHERE title = :t"), {"t": "hello"}).all()
    assert queries.tables == ["books"]
    assert queries[0].fingerprint == "SELECT id FROM books WHERE title = ?"
    assert queries[0].source.startswith("tests/test_sqlalchemy.py:")


def test_savepoints_are_ignored(session):
    with assert_queries(exactly=1), session.begin_nested():
        session.add(Author(name="x"))


def test_single_table_inheritance_is_refused():
    with pytest.raises(ValueError, match=r"Editor shares the 'authors' table with Author"):
        assert_queries(Editor)


def test_matching(session):
    with assert_queries("authors", matching=re.compile(r"WHERE"), exactly=1):
        session.scalars(select(Author).where(Author.name == "ada")).all()
        session.scalars(select(Author)).all()


def test_nested_captures_each_keep_their_own_queries(session):
    with capture_queries() as outer:
        with capture_queries() as inner:
            session.scalars(select(Author)).all()
        session.scalars(select(Book)).all()
    assert inner.tables == ["authors"]
    assert outer.tables == ["authors", "books"]


def test_decorates_a_coroutine_function(session):
    @assert_no_queries()
    async def load():
        session.scalars(select(Author)).all()

    with pytest.raises(AssertionError, match="expected block not to query the database"):
        asyncio.run(load())


def test_each_call_of_a_decorated_function_is_its_own_block(session):
    @assert_no_queries("authors")
    def load(depth):
        if depth:
            load(depth - 1)
            session.scalars(select(Author)).all()  # in the outer call's block only
        else:
            session.scalars(select(Book)).all()

    with pytest.raises(AssertionError, match="expected block not to query 'authors'"):
        load(1)


def test_asyncio_queries_have_call_sites():
    from sqlalchemy.ext.asyncio import create_async_engine

    async def lookup(conn, author_id):
        return (await conn.execute(select(Author).where(Author.id == author_id))).all()

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with engine.connect() as conn:
            with assert_no_n_plus_one(), capture_queries() as queries:
                await lookup(conn, 1)  # one lookup here
                await lookup(conn, 2)  # and another, from a different line
            with assert_n_plus_one(on=Author):
                for author_id in (1, 2):
                    await lookup(conn, author_id)
        await engine.dispose()
        return queries

    queries = asyncio.run(run())
    assert queries[0].source.startswith("tests/test_sqlalchemy.py:")
    assert queries[0].source.endswith(" in lookup")


def test_engines_on_one_database_are_one_database(tmp_path):
    url = f"sqlite:///{tmp_path}/app.db"
    engine = create_engine(url)
    with assert_n_plus_one(), capture_queries() as queries:
        for i in range(2):  # execution_options() gives an Engine that shares the pool
            with engine.execution_options(logging_token=f"t{i}").connect() as conn:
                conn.execute(text("SELECT 1")).all()
        with create_engine(url).connect() as conn:  # and so does a fresh engine on the same URL
            conn.execute(text("SELECT 1")).all()
    assert {q.database for q in queries} == {"app.db"}


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("sqlite://", ":memory:"),
        ("sqlite:////var/data/app.db", "app.db"),
        ("postgresql+psycopg://me:secret@db.internal:5433/shop", "shop@db.internal:5433"),
        ("postgresql://localhost/shop", "shop@localhost"),
    ],
)
def test_database_names_are_short_and_stable(url, name):
    from sqlalchemy.engine import make_url

    from pytest_query.backends.sqlalchemy import database_name

    assert database_name(make_url(url)) == name


def test_known_tables_are_the_models_and_the_engines_tables(tmp_path, monkeypatch):
    from pytest_query.backends import sqlalchemy

    monkeypatch.setattr(sqlalchemy, "_engines", weakref.WeakSet())  # none left from other tests
    engine = create_engine("sqlite://")
    with engine.connect() as conn:
        conn.execute(text(f"ATTACH DATABASE '{tmp_path}/other.db' AS other"))
        conn.execute(text("CREATE TABLE raw_things (id int)"))
        conn.execute(text("CREATE TABLE other.things (id int)"))
        conn.commit()
        with capture_queries() as queries:
            known = sqlalchemy.known_tables()
    assert {"authors", "books", "raw_things", "other.things"} <= known
    assert len(queries) == 0  # its introspection isn't the block's


def test_known_tables_are_unknown_with_an_asyncio_engine(monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine

    from pytest_query.backends import sqlalchemy

    monkeypatch.setattr(sqlalchemy, "_engines", weakref.WeakSet())

    async def connect():
        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.connect():
            pass
        return engine

    engine = asyncio.run(connect())
    assert sqlalchemy.known_tables() is None
    asyncio.run(engine.dispose())


def test_a_table_name_target_leaves_an_asyncio_database_alone():
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    async def run():
        engine = create_async_engine("sqlite+aiosqlite://")  # one connection: dropping it drops the database
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine) as session:
            with assert_queries("authors"):
                (await session.scalars(select(Author))).all()
            (await session.scalars(select(Author))).all()
        await engine.dispose()

    asyncio.run(run())
