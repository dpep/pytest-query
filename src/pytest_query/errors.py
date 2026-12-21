"""How pytest-query's own errors read."""

from __future__ import annotations

__all__ = ["hide_own_errors"]


def hide_own_errors(excinfo) -> bool:
    """For pytest's ``__tracebackhide__``: drop a module's frames from the
    failures and refusals it raises, so the traceback ends at the caller's
    line. --full-trace still shows them."""
    return excinfo is not None and excinfo.errisinstance((AssertionError, ValueError, TypeError, RuntimeError))
