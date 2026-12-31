"""REQ-F-049, #507: a coroutine the handler called and never awaited is an
``UNAWAITED_COROUTINE`` warning, for def and async def handlers alike"""

from __future__ import annotations

import asyncio
import gc
import io
import itertools
import json
import threading
import warnings
import weakref
from collections.abc import Coroutine
from typing import Any

import pytest

from treaty import App, Ctx, NoArgs


async def deploy() -> None:
    await asyncio.sleep(0)


def run(app: App, argv: list[str]) -> tuple[int, dict[str, Any]]:
    out = io.StringIO()
    code = app.run(argv, stdout=out, stderr=io.StringIO(), env={}, isatty=False)
    envelope: dict[str, Any] = json.loads(out.getvalue())
    return code, envelope


def unawaited(envelope: dict[str, Any]) -> list[list[str]]:
    return [
        w["context"]["coroutines"]
        for w in envelope["warnings"]
        if w["code"] == "UNAWAITED_COROUTINE"
    ]


def test_a_def_handler_that_forgets_an_await_answers_unawaited_coroutine() -> None:
    app = App("aio", version="1.0.0")

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        deploy()
        return {}

    before = warnings.showwarning
    # Python's own RuntimeWarning is still written, as before
    with pytest.warns(RuntimeWarning, match="coroutine 'deploy' was never awaited"):
        code, envelope = run(app, ["forgot"])
    assert code == 0 and envelope["ok"] is True
    assert unawaited(envelope) == [["deploy"]]
    assert warnings.showwarning is before


def test_a_coroutine_kept_in_a_local_until_the_handler_returns_is_reported() -> None:
    app = App("aio", version="1.0.0")

    async def publish() -> None:
        await asyncio.sleep(0)

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    def forgot(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        held = [publish()]
        return {"held": len(held)}

    code, envelope = run(app, ["forgot"])
    assert code == 0 and envelope["data"] == {"held": 1}
    assert unawaited(envelope) == [[publish.__qualname__]]


def test_an_async_handler_that_forgets_an_await_answers_unawaited_coroutine() -> None:
    app = App("aio", version="1.0.0")

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    async def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        deploy()
        await asyncio.sleep(0)
        return {}

    code, envelope = run(app, ["forgot"])
    assert code == 0 and envelope["ok"] is True
    assert unawaited(envelope) == [["deploy"]]


def test_a_forgotten_await_in_a_task_the_async_handler_awaited_is_reported() -> None:
    app = App("aio", version="1.0.0")

    async def notify() -> None:
        await asyncio.sleep(0)

    async def helper() -> None:
        notify()
        deploy()

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    async def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        await asyncio.create_task(helper())
        return {}

    code, envelope = run(app, ["forgot"])
    assert code == 0
    assert unawaited(envelope) == [sorted(["deploy", notify.__qualname__])]


def test_a_handler_that_awaits_its_work_answers_no_new_warning() -> None:
    app = App("aio", version="1.0.0")

    @app.command("sync", description="Sync", danger_level="safe", exit_codes=())
    def sync(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command("async", description="Async", danger_level="safe", exit_codes=())
    async def async_(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        await deploy()
        return {}

    for argv in (["sync"], ["async"]):
        code, envelope = run(app, argv)
        assert code == 0 and envelope["warnings"] == []


def test_app_call_reports_a_forgotten_await() -> None:
    app = App("aio", version="1.0.0")

    async def migrate() -> None:
        await asyncio.sleep(0)

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        migrate()
        return {}

    envelope = app.call("forgot", {}).to_json()
    assert envelope["ok"] is True
    assert unawaited(envelope) == [[migrate.__qualname__]]


def test_concurrent_runs_keep_their_own_forgotten_awaits() -> None:
    """Runs on threads overlap: each reports its own coroutines, never another's"""
    app = App("aio", version="1.0.0")
    barrier = threading.Barrier(2, timeout=10)
    counter = itertools.count()

    def fresh() -> Coroutine[Any, Any, None]:
        async def task() -> None:
            await asyncio.sleep(0)

        # A name of its own each time, so Python's once-per-line filter never hides it
        task.__qualname__ = f"task_{next(counter)}"
        return task()

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        barrier.wait()
        fresh()
        barrier.wait()
        return {}

    @app.command("clean", description="Clean", danger_level="safe", exit_codes=())
    def clean(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        barrier.wait()
        barrier.wait()
        return {}

    before = warnings.showwarning
    results: dict[str, list[dict[str, Any]]] = {"forgot": [], "clean": []}

    def calls(path: str) -> None:
        for _ in range(20):
            results[path].append(app.call(path, {}).to_json())

    threads = [threading.Thread(target=calls, args=(path,)) for path in results]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results["forgot"]) == len(results["clean"]) == 20
    reported = [unawaited(e) for e in results["forgot"]]
    assert all(len(r) == 1 for r in reported), reported
    assert len({name for [names] in reported for name in names}) == 20
    assert all(e["warnings"] == [] for e in results["clean"])
    assert warnings.showwarning is before


def test_a_coroutine_the_garbage_collector_frees_is_reported_in_no_run() -> None:
    """#555: a coroutine run A left in a reference cycle, freed by a collection inside
    run B's handler, is not B's forgotten await; B's own is still reported"""
    app = App("aio", version="1.0.0")
    refs: list[weakref.ref[Coroutine[Any, Any, None]]] = []

    async def cyclic() -> None:
        await asyncio.sleep(0)

    async def own() -> None:
        await asyncio.sleep(0)

    @app.command("leave", description="Leave", danger_level="safe", exit_codes=())
    def leave(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        coroutine = cyclic()
        refs.append(weakref.ref(coroutine))
        cycle: list[object] = [coroutine]
        cycle.append(cycle)
        return {}

    @app.command("collect", description="Collect", danger_level="safe", exit_codes=())
    def collect(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        assert refs[0]() is not None, "an earlier collection freed the coroutine"
        gc.collect()
        assert refs[0]() is None
        own()
        return {}

    def entries() -> int:
        return len([c for c in gc.callbacks if c.__module__.startswith("treaty")])

    # An earlier test's run a timeout abandoned may still be in its handler on this
    # worker, keeping the entry on: these runs only must leave none of their own
    already = entries()
    before = warnings.showwarning
    # An automatic collection between the runs would free the cycle before collect's
    # own gc.collect(), so keep it off until both runs are done (#713)
    enabled = gc.isenabled()
    gc.disable()
    try:
        assert app.call("leave", {}).to_json()["warnings"] == []
        envelope = app.call("collect", {}).to_json()
    finally:
        if enabled:
            gc.enable()
    assert envelope["ok"] is True
    assert unawaited(envelope) == [[own.__qualname__]]
    assert warnings.showwarning is before
    assert entries() <= already


def test_a_collection_the_last_run_left_during_does_not_mute_its_thread() -> None:
    """#555: the last run's leaving takes the ``gc.callbacks`` entry off while another
    thread collects, so that collection's ``stop`` never comes; a later run on that
    thread still reports its own forgotten await"""
    app = App("aio", version="1.0.0", default_timeout=None)
    entered, finalizing, left = threading.Event(), threading.Event(), threading.Event()
    collector: list[threading.Thread] = []

    class Slow:
        def __init__(self) -> None:
            self.cycle = self

        def __del__(self) -> None:
            if threading.current_thread() in collector:
                finalizing.set()
                left.wait(10)

    @app.command("hold", description="Hold", danger_level="safe", exit_codes=())
    def hold(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        entered.set()
        assert finalizing.wait(10)
        return {}

    @app.command("forgot", description="Forgot", danger_level="safe", exit_codes=())
    def forgot(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        deploy()
        return {}

    envelopes: list[dict[str, Any]] = []

    def collect_then_forget() -> None:
        assert entered.wait(10)
        Slow()
        gc.collect()
        envelopes.append(app.call("forgot", {}).to_json())

    collector.append(threading.Thread(target=collect_then_forget))
    collector[0].start()
    assert app.call("hold", {}).to_json()["ok"] is True
    left.set()
    collector[0].join(10)
    assert unawaited(envelopes[0]) == [["deploy"]]


def test_a_handler_that_takes_the_gc_entry_off_still_gets_the_hook_put_back() -> None:
    """#555: a handler that takes treaty's ``gc.callbacks`` entry off neither crashes
    nor keeps the ``showwarning`` hook installed"""
    app = App("aio", version="1.0.0")

    @app.command("drop", description="Drop", danger_level="safe", exit_codes=())
    def drop(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        for callback in [c for c in gc.callbacks if c.__module__.startswith("treaty")]:
            gc.callbacks.remove(callback)
        return {}

    before = warnings.showwarning
    assert app.call("drop", {}).to_json()["ok"] is True
    assert warnings.showwarning is before


def test_a_run_whose_hook_was_taken_off_does_not_keep_the_next_runs_hook() -> None:
    """#556: a run still in its handler, such as one a timeout abandoned, whose hook a
    ``catch_warnings`` took off as it exited, keeps no later run's hook installed"""
    app = App("aio", version="1.0.0")
    entered, release = threading.Event(), threading.Event()

    @app.command("held", description="Held", danger_level="safe", exit_codes=())
    def held(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        entered.set()
        release.wait(10)
        return {}

    @app.command("quick", description="Quick", danger_level="safe", exit_codes=())
    def quick(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    before = warnings.showwarning
    thread = threading.Thread(target=app.call, args=("held", {}))
    try:
        # As pytest does around each test: the hook in place at the exit is put back
        with warnings.catch_warnings():
            thread.start()
            assert entered.wait(10)
        assert warnings.showwarning is before
        assert app.call("quick", {}).to_json()["ok"] is True
        assert warnings.showwarning is before
    finally:
        release.set()
        thread.join()
    assert warnings.showwarning is before
