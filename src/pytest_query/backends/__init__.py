"""ORM hooks, one module per ORM. Each module's ``install()`` hooks its ORM
once, globally, and returns whether the ORM is installed; its ``table()``
resolves that ORM's models. The rest of the package goes through here."""

from __future__ import annotations

from ..query import Table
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


_known: set[str] | None = None


def known_tables(*, fresh: bool = False) -> set[str] | None:
    """Every table the ORMs' models and the databases know, schema-qualified
    outside the default schema; None when that can't be vouched for (a
    database that can't be read, or nothing known). Read once, again when
    fresh. Its queries are never captured."""
    global _known
    if _known is None or fresh:
        found = [django.known_tables(), sqlalchemy.known_tables()]
        _known = None if None in found else set().union(*found) or None
    return _known
