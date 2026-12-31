"""An ``Exit`` whose data holds a value whose ``__class__`` read raises is refused as
NaN in it is, with its envelope, never a ``HANDLER_CRASHED`` (#755): ``isinstance``
reads ``__class__`` through the value's ``__getattribute__``, user code."""

import dataclasses
import io
import json
from typing import Any

import pytest

from treaty import App, Ctx, Exit, NoArgs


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


def run(data: object) -> tuple[int, Any, str]:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        raise Exit.NOT_FOUND("missing", data=data)

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, json.loads(out.getvalue()), err.getvalue()


@pytest.mark.parametrize("make", [Unreadable, NoClass])
@pytest.mark.parametrize(
    "shape",
    [
        lambda v: v,
        lambda v: {"v": v},
        lambda v: [1, v],
        lambda v: {"v": [1, v]},
        lambda v: {"rows": [Row(v)]},
        lambda v: Row(v),
    ],
)
def test_exit_data_whose_class_cant_be_read_is_refused_as_nan_is(make: type, shape: Any) -> None:
    nan_code, nan_envelope, _ = run(shape(float("nan")))
    code, envelope, err = run(shape(make()))
    error = envelope["error"]
    assert error["code"] == nan_envelope["error"]["code"]
    assert error["code"] != "HANDLER_CRASHED"
    assert code == nan_code
    assert envelope["meta"]["exit_code"] == nan_envelope["meta"]["exit_code"]
    assert error["context"] == nan_envelope["error"]["context"]
    assert "class can't be read" in error["message"]
    assert "boom" not in error["message"]
    assert "no class" not in error["message"]
    assert "Traceback" not in err


@pytest.mark.parametrize("make", [Unreadable, NoClass])
@pytest.mark.parametrize("shape", [lambda k: {k: 1}, lambda k: {"v": {k: 1}}])
def test_an_exit_data_key_whose_class_cant_be_read_is_refused(make: type, shape: Any) -> None:
    code, envelope, err = run(shape(make()))
    error = envelope["error"]
    assert error["code"] == "INVALID_EXIT"
    assert code == envelope["meta"]["exit_code"]
    assert "boom" not in error["message"]
    assert "no class" not in error["message"]
    assert "Traceback" not in err
