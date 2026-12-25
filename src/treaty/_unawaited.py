"""Coroutines a handler called and never awaited, reported as ``UNAWAITED_COROUTINE``
(REQ-F-049, D-20, #507)

Python reports such a coroutine as it is freed, with ``RuntimeWarning: coroutine '...'
was never awaited``. While a run calls its handler, ``warnings.showwarning`` is wrapped
once for the process: the wrapper notes the coroutine's name in the run that is current
in the warning's context, then writes the warning as before. A run's notes live in a
context variable, so concurrent runs on threads never see each other's, and the filters
are never swapped, so this is safe without context-aware warnings too. The wrapper is
taken off as the last run ends, unless another hook was put over it meanwhile.

Caught: a coroutine freed while the handler runs, on its thread or, for an async
handler, on the run's loop in the handler's context, such as one called as a bare
statement or held in a local until the handler returns. Not caught: one kept alive past
the handler's return, such as in a reference cycle or a global; one Python does not
report, such as under an ``ignore`` filter, or under the ``default`` action for the
second time at the same line in a long-lived process.
"""

from __future__ import annotations

import contextvars
import re
import threading
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, TextIO

if TYPE_CHECKING:
    from ._context import Ctx

UNAWAITED_COROUTINE = "UNAWAITED_COROUTINE"

_NEVER_AWAITED = re.compile(r"coroutine '(?P<name>[^']+)' was never awaited")

_seen: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar(
    "treaty_unawaited", default=None
)
"""The names noted for the run current in this context; None outside a handler call"""

_lock = threading.Lock()
_runs = 0
_hook: _Hook | None = None


class _Hook:
    """The ``warnings.showwarning`` that notes a never-awaited coroutine, then hands the
    warning on to the hook it replaced"""

    __slots__ = ("previous",)

    def __init__(self, previous: Callable[..., object]) -> None:
        self.previous = previous

    def __call__(
        self,
        message: Warning | str,
        category: type[Warning],
        filename: str,
        lineno: int,
        file: TextIO | None = None,
        line: str | None = None,
    ) -> None:
        seen = _seen.get()
        if seen is not None and issubclass(category, RuntimeWarning):
            match = _NEVER_AWAITED.match(str(message))
            if match is not None:
                seen.append(match["name"])
        self.previous(message, category, filename, lineno, file, line)


def _enter() -> None:
    global _runs, _hook
    with _lock:
        _runs += 1
        current = warnings.showwarning
        if isinstance(current, _Hook):
            _hook = current
        else:
            _hook = _Hook(current)
            warnings.showwarning = _hook


def _leave() -> None:
    global _runs, _hook
    with _lock:
        _runs -= 1
        if _runs == 0 and _hook is not None:
            if warnings.showwarning is _hook:
                warnings.showwarning = _hook.previous  # type: ignore[assignment]
            _hook = None


def watched[T](call: Callable[[], T], ctx: Ctx) -> T:
    """``call()``, the handler's call; once it returns, the coroutines freed unawaited
    meanwhile are an ``UNAWAITED_COROUTINE`` warning on ``ctx``. Exit code and ``ok``
    stay as the handler made them."""
    seen: list[str] = []
    token = _seen.set(seen)
    _enter()
    try:
        result = call()
    finally:
        _leave()
        _seen.reset(token)
    if seen:
        names = sorted(set(seen))
        ctx.warn(
            UNAWAITED_COROUTINE,
            f"the handler called {len(names)} coroutine function(s) without awaiting the "
            "coroutine, so their work never ran: await them",
            coroutines=names,
        )
    return result
