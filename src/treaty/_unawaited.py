"""Coroutines a handler called and never awaited, reported as ``UNAWAITED_COROUTINE``
(REQ-F-049, D-20, #507)

Python reports such a coroutine as it is freed, with ``RuntimeWarning: coroutine '...'
was never awaited``. While a run calls its handler, ``warnings.showwarning`` is wrapped
once for the process: the wrapper notes the coroutine's name in the run that is current
in the warning's context, then writes the warning as before. A run's notes live in a
context variable, so concurrent runs on threads never see each other's, and the filters
are never swapped, so this is safe without context-aware warnings too. The wrapper is
taken off as the last run that entered under it ends, unless another hook was put over
it meanwhile. Each wrapper counts its own runs: a run still in its handler, such as one
a timeout abandoned, whose wrapper a ``catch_warnings`` took off keeps no later
wrapper on (#556). In the same window, a ``gc.callbacks`` entry marks a thread while it
runs a garbage collection pass, and the wrapper notes nothing on a thread so marked: a
coroutine the collector frees may belong to any run, such as an earlier one that left
it in a reference cycle, so it is reported in none (D-23, #555).

Caught: a coroutine freed while the handler runs, on its thread or, for an async
handler, on the run's loop in the handler's context, such as one called as a bare
statement or held in a local until the handler returns. Not caught: one kept alive past
the handler's return, such as in a reference cycle or a global; one the garbage
collector frees, in any run, such as one in a reference cycle; one Python does not
report, such as under an ``ignore`` filter, or under the ``default`` action for the
second time at the same line in a long-lived process.
"""

from __future__ import annotations

import contextvars
import gc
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
"""Held while a run enters or leaves a hook"""


class _Collecting(threading.local):
    """Whether this thread is inside a garbage collection pass"""

    active = False


_collecting = _Collecting()
"""A fresh one each time ``_on_collection`` is registered: a collection running as the
last run left gets no ``stop``, and its thread's mark is dropped with the old one"""


def _on_collection(phase: str, info: dict[str, int]) -> None:
    """The ``gc.callbacks`` entry: marks this thread while it collects (D-23, #555)"""
    _collecting.active = phase == "start"


_runs = 0
"""The runs in their handler call, under any hook; ``_on_collection`` is registered
while there is one"""


class _Hook:
    """The ``warnings.showwarning`` that notes a never-awaited coroutine, then hands the
    warning on to the hook it replaced"""

    __slots__ = ("previous", "runs")

    def __init__(self, previous: Callable[..., object]) -> None:
        self.previous = previous
        self.runs = 0
        """The runs that entered under this hook and are still in their handler"""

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
        if seen is not None and not _collecting.active and issubclass(category, RuntimeWarning):
            match = _NEVER_AWAITED.match(str(message))
            if match is not None:
                seen.append(match["name"])
        self.previous(message, category, filename, lineno, file, line)


def _enter() -> _Hook:
    """The hook in place, joined, or a new one put over the current hook"""
    global _runs, _collecting
    with _lock:
        if _runs == 0:
            _collecting = _Collecting()
            gc.callbacks.append(_on_collection)
        _runs += 1
        current = warnings.showwarning
        if isinstance(current, _Hook):
            hook = current
        else:
            hook = _Hook(current)
            warnings.showwarning = hook
        hook.runs += 1
        return hook


def _leave(hook: _Hook) -> None:
    """Leave ``hook``; the last of its runs takes it off, unless it is no longer in place,
    and the last run takes ``_on_collection`` off, unless something else already did"""
    global _runs
    with _lock:
        _runs -= 1
        if _runs == 0 and _on_collection in gc.callbacks:
            gc.callbacks.remove(_on_collection)
        hook.runs -= 1
        if hook.runs == 0 and warnings.showwarning is hook:
            warnings.showwarning = hook.previous  # type: ignore[assignment]


def watched[T](call: Callable[[], T], ctx: Ctx) -> T:
    """``call()``, the handler's call; once it returns, the coroutines freed unawaited
    meanwhile are an ``UNAWAITED_COROUTINE`` warning on ``ctx``. Exit code and ``ok``
    stay as the handler made them."""
    seen: list[str] = []
    token = _seen.set(seen)
    hook = _enter()
    try:
        result = call()
    finally:
        _leave(hook)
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
