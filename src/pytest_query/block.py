"""Context managers that also decorate, every kind of function included."""

from __future__ import annotations

import contextlib
import copy
import functools
import inspect
from collections.abc import Callable
from types import TracebackType
from typing import Any, TypeVar, cast

from .errors import hide_own_errors

__all__ = ["Block"]

__tracebackhide__ = hide_own_errors

_F = TypeVar("_F", bound=Callable[..., Any])


class Block:
    """A context manager whose instances decorate functions. Each call enters a
    copy, so a subclass keeps the state of a block on self."""

    def __call__(self, func: _F) -> _F:
        """As a decorator, each call of func is its own block, checked when
        the call returns, or a generator finishes. A block counts every query
        made while it is open, so an outer call's block also counts its
        recursive calls' queries, and other threads'."""
        if isinstance(func, (classmethod, staticmethod)):
            return cast("_F", type(func)(self(func.__func__)))
        if isinstance(func, type):
            raise TypeError(f"decorate its methods instead of the class {func.__name__}")
        if not callable(func):
            raise TypeError(f"move this below @{type(func).__name__}, onto the function it wraps")
        call = type(func).__call__
        if inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call) or inspect.isgeneratorfunction(call):
            raise TypeError(f"decorate the __call__ method of {type(func).__name__} instead of the object")
        return _decorate(self, func)

    def __enter__(self) -> Any:
        raise NotImplementedError

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        raise NotImplementedError


def _decorate(cm: Block, func: _F) -> _F:
    """Each call of func runs inside a fresh copy of cm, a coroutine's or
    generator's body included, as contextlib.ContextDecorator does from
    Python 3.15."""
    wrapper = functools.wraps(func)
    if inspect.isasyncgenfunction(func):

        async def asyncgen_inner(*args, **kwargs):
            with copy.copy(cm):
                async with contextlib.aclosing(func(*args, **kwargs)) as gen:
                    async for value in gen:
                        yield value

        return cast("_F", wrapper(asyncgen_inner))
    if inspect.iscoroutinefunction(func):

        async def async_inner(*args, **kwargs):
            with copy.copy(cm):
                return await func(*args, **kwargs)

        return cast("_F", wrapper(async_inner))
    if inspect.isgeneratorfunction(func):

        def gen_inner(*args, **kwargs):
            with copy.copy(cm), contextlib.closing(func(*args, **kwargs)) as gen:
                return (yield from gen)

        return cast("_F", wrapper(gen_inner))

    def inner(*args, **kwargs):
        with copy.copy(cm):
            return func(*args, **kwargs)

    return cast("_F", wrapper(inner))
