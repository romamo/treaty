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


@pytest.mark.parametrize("make", [Unreadable, NoClass])
def test_a_data_key_whose_class_cant_be_read_is_refused(make: type) -> None:
    code, envelope, err = run({"v": {make(): 1}})
    assert envelope["error"]["code"] == "INVALID_OUTPUT"
    assert code == envelope["meta"]["exit_code"]
    assert "Traceback" not in err
