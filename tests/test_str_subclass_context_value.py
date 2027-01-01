"""A top-level context value of a ``str`` subclass whose ``__format__`` or ``__str__``
raises is printed ``[UNPRINTABLE]`` on a plain stderr line, never crashing the run (#657)."""

import io
from enum import StrEnum

import pytest

from treaty import App, Ctx, NoArgs, ParseError


def run(context: dict[object, object]) -> tuple[int, str, str]:
    app = App("probe", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise ParseError("bad", context=context)

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["go", "--format", "plain"],
        stdin=io.StringIO(""),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


class RaisingFormat(str):
    def __format__(self, spec: str) -> str:
        raise RuntimeError("boom")


class RaisingStr(str):
    def __str__(self) -> str:
        raise RuntimeError("boom")


class Inner(str):
    def __format__(self, spec: str) -> str:
        raise RuntimeError("boom")


class FormatsToSubclass(str):
    def __format__(self, spec: str) -> str:
        return Inner("inner")


class OwnText(str):
    def __str__(self) -> str:
        return "own text"


class Color(StrEnum):
    RED = "red"


def assert_one_error(code: int, out: str, err: str) -> list[str]:
    assert code == 1 and out == ""
    assert "Traceback" not in err
    lines = err.splitlines()
    assert lines[0] == "probe: VALIDATION_AFTER_START: Bad."
    assert sum(line.startswith("probe: ") for line in lines) == 1
    return lines


@pytest.mark.parametrize("value", [RaisingFormat("x"), RaisingStr("x")], ids=["format", "str"])
def test_a_raising_str_subclass_value_prints_unprintable(value: str) -> None:
    lines = assert_one_error(*run({"v": value}))
    assert "  v: [UNPRINTABLE]" in lines


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (OwnText("x"), "own text"),
        (Color.RED, "red"),
        (FormatsToSubclass("x"), "inner"),
        ("plain", "plain"),
    ],
    ids=["own-text", "strenum", "formats-to-subclass", "str"],
)
def test_a_str_value_prints_its_text(value: str, text: str) -> None:
    lines = assert_one_error(*run({"v": value}))
    assert f"  v: {text}" in lines


@pytest.mark.parametrize(
    ("key", "text"),
    [(RaisingFormat("k"), "k"), (RaisingStr("k"), "[UNPRINTABLE]")],
    ids=["format", "str"],
)
def test_a_raising_str_subclass_key_prints(key: str, text: str) -> None:
    lines = assert_one_error(*run({key: 1}))
    assert f"  {text}: 1" in lines
