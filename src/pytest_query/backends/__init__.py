"""ORM hooks, one module per ORM. Each module's ``install()`` hooks its ORM
once, globally, and returns whether the ORM is installed; its ``table()``
resolves that ORM's models. The rest of the package goes through here."""

from __future__ import annotations

from ..targets import Column, Table
from . import django, sqlalchemy


def install() -> bool:
    """Hooks every installed ORM; whether any is."""
    hooked = [django.install(), sqlalchemy.install()]
    return any(hooked)


def model_table(target) -> Table | None:
    """The table of a model (or SQLAlchemy Table), or None if no ORM knows it."""
    return django.table(target) or sqlalchemy.table(target)


def model_column(target) -> Column | None:
    """The column of a Django model's field, or None if it isn't one."""
    return django.column(target)


def several_databases() -> bool | None:
    """Whether the project configures more than one database; None if no ORM
    says."""
    return django.several_databases()


def known_tables() -> set[str]:
    """Every table the ORMs' models map to, schema-qualified where the model
    says. Read from the models alone: no database is touched."""
    return django.known_tables() | sqlalchemy.known_tables()


def models_named(name: str) -> list[type]:
    """The models with this class name, or Django label ("shop.Order")."""
    return django.models_named(name) + sqlalchemy.models_named(name)
