"""ORM hooks, one module per ORM. Each module's ``install()`` hooks its ORM
once, globally, and returns whether the ORM is installed; its ``table()``
resolves that ORM's models. The rest of the package goes through here."""

from __future__ import annotations

from ..targets import Table
from . import django, sqlalchemy


def install() -> bool:
    """Hooks every installed ORM; whether any is."""
    hooked = [django.install(), sqlalchemy.install()]
    return any(hooked)


def model_table(target) -> Table | None:
    """The table of a model (or SQLAlchemy Table), or None if no ORM knows it."""
    return django.table(target) or sqlalchemy.table(target)


def several_databases() -> bool | None:
    """Whether the project configures more than one database; None if no ORM
    says."""
    return django.several_databases()


def known_tables() -> set[str]:
    """Every table the ORMs' models map to, schema-qualified where the model
    says. Read from the models alone: no database is touched."""
    return django.known_tables() | sqlalchemy.known_tables()


def labelled_model(label: str) -> type | None:
    """The Django model with this label ("shop.Order"), ignoring case."""
    return django.labelled_model(label)
