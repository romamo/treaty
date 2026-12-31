"""A handler's data holding a value whose ``__class__`` read raises is refused as
``INVALID_OUTPUT``, with its envelope, as NaN is, never a ``HANDLER_CRASHED`` (#750):
``isinstance`` reads ``__class__`` through the value's ``__getattribute__``, user code."""

import dataclasses
import io
import json
from typing import Any

import pytest

from treaty import App, Ctx, NoArgs


class Unreadable:
    """An object every attribute read of raises, ``__class__`` included"""

    def __getattribute__(self, name: str) -> object:
        raise RuntimeError("boom")


class NoClass:
    """An object whose ``__class__`` property raises"""

    @property  # type: ignore[misc]
    def __class__(self) -> type:  # type: ignore[override]
        raise RuntimeError("no class")


@dataclasses.dataclass
class Row:
    v: object


def run(data: dict[str, object]) -> tuple[int, Any, str]:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return data

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, json.loads(out.getvalue()), err.getvalue()


@pytest.mark.parametrize("make", [Unreadable, NoClass])
@pytest.mark.parametrize(
    ("shape", "path"),
    [
        (lambda v: {"v": v}, "v"),
        (lambda v: {"v": [1, v]}, "v[1]"),
        (lambda v: {"rows": [Row(v)]}, "rows[0].v"),
    ],
)
def test_data_whose_class_cant_be_read_is_refused_as_nan_is(
    make: type, shape: Any, path: str
) -> None:
    nan_code, nan_envelope, _ = run(shape(float("nan")))
    code, envelope, err = run(shape(make()))
    error = envelope["error"]
    assert error["code"] == nan_envelope["error"]["code"] == "INVALID_OUTPUT"
    assert code == nan_code
    assert envelope["meta"]["exit_code"] == nan_envelope["meta"]["exit_code"]
    assert error["context"]["path"] == path
    assert "class can't be read" in error["message"]
    assert "Traceback" not in err


def run_whole(value: object, *, is_async: bool) -> tuple[int, Any, str]:
    app = App("probe", version="1.0.0")

    if is_async:

        @app.command("get", description="Get", danger_level="safe", exit_codes=())
        async def aget(args: NoArgs, ctx: Ctx) -> dict[str, object]:
            return value  # type: ignore[return-value]

    else:

        @app.command("get", description="Get", danger_level="safe", exit_codes=())
        def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
            return value  # type: ignore[return-value]

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, json.loads(out.getvalue()), err.getvalue()


@pytest.mark.parametrize("is_async", [False, True])
@pytest.mark.parametrize("make", [Unreadable, NoClass])
def test_a_whole_result_whose_class_cant_be_read_is_refused(make: type, is_async: bool) -> None:
    """The handler's whole result, not just a value inside it (#756): the awaitable check
    on a def handler's result read its class and crashed"""
    nan_code, nan_envelope, _ = run_whole(float("nan"), is_async=is_async)
    code, envelope, err = run_whole(make(), is_async=is_async)
    error = envelope["error"]
    assert error["code"] == nan_envelope["error"]["code"] == "INVALID_OUTPUT"
    assert code == nan_code
    assert envelope["meta"]["exit_code"] == nan_envelope["meta"]["exit_code"]
    assert "class can't be read" in error["message"]
    assert "boom" not in error["message"]
    assert "no class" not in error["message"]
    assert "Traceback" not in err


def run_passthrough(value: object) -> tuple[int, Any, str]:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=(), passthrough=True)
    def get(args: NoArgs, ctx: Ctx) -> int:
        return value  # type: ignore[return-value]

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, json.loads(err.getvalue().splitlines()[-1]), err.getvalue()


@pytest.mark.parametrize("make", [Unreadable, NoClass])
def test_a_passthrough_exit_code_whose_class_cant_be_read_is_refused(make: type) -> None:
    """Past the awaitable check, a passthrough handler's result met the exit code checks,
    which read its class too, and the error escaped App.run (#756)"""
    str_code, str_envelope, _ = run_passthrough("x")
    code, envelope, err = run_passthrough(make())
    error = envelope["error"]
    assert error["code"] == str_envelope["error"]["code"] == "INVALID_EXIT"
    assert code == str_code == envelope["meta"]["exit_code"]
    assert "boom" not in err
    assert "no class" not in err
    assert "Traceback" not in err


@pytest.mark.parametrize("make", [Unreadable, NoClass])
def test_a_data_key_whose_class_cant_be_read_is_refused(make: type) -> None:
    code, envelope, err = run({"v": {make(): 1}})
    assert envelope["error"]["code"] == "INVALID_OUTPUT"
    assert code == envelope["meta"]["exit_code"]
    assert "Traceback" not in err
