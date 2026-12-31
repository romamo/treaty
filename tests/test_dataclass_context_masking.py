"""A dataclass in a warning's or an error's context has its credential-named fields
masked on the stderr log layer, as a credential-named key is there (REQ-F-034, #745)."""

import io
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import pytest

from treaty import App, Ctx, NoArgs, ParseError


@dataclass
class Box:
    name: str
    password: str


@dataclass
class Outer:
    box: Box
    n: int


@dataclass
class Plain:
    name: str
    n: int


@dataclass
class Custom:
    password: str

    def __repr__(self) -> str:
        return f"<Custom {self.password}>"


@dataclass
class Hidden:
    name: str
    password: str = field(repr=False)


class Loud:
    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@dataclass
class Noisy:
    password: str
    loud: Loud


@dataclass(slots=True)
class Unset:
    password: str


@dataclass
class Loop:
    password: str
    me: object = None


def unset() -> Unset:
    value = Unset("hunter2")
    del value.password
    return value


def loop() -> Loop:
    value = Loop("hunter2")
    value.me = value
    return value


def context() -> dict[str, object]:
    return {
        "box": Box("b", "hunter2"),
        "items": [{"box": Box("b", "hunter2")}],
        "outer": Outer(Box("b", "hunter2"), 1),
        "custom": Custom("hunter2"),
        "plain": Plain("b", 1),
        "hidden": Hidden("b", "hunter2"),
    }


MASKED = "Box(name='b', password='[REDACTED]')"
LOGGED = {
    "box": MASKED,
    "items": [{"box": MASKED}],
    "outer": f"Outer(box={MASKED}, n=1)",
    "custom": "[REDACTED]",
    "plain": "Plain(name='b', n=1)",
    "hidden": "Hidden(name='b')",
}


Make = Callable[[], dict[str, object]]


def app_for(build: Make) -> App:
    app = App("probe", version="1.0.0")

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        ctx.warn("CODE", "w", **build())
        return {"n": 1}

    @app.command("tail", description="Tail", danger_level="safe", exit_codes=(), streaming=True)
    def tail(args: NoArgs, ctx: Ctx) -> Iterator[dict[str, int]]:
        ctx.warn("CODE", "w", **build())
        yield {"n": 0}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        raise ParseError("bad", context=build())

    return app


def run(argv: list[str], make: Make = context) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = app_for(make).run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("argv", [["warn"], ["tail", "--stream"]])
def test_issue_repro_the_ndjson_warning_line_masks_a_dataclass_field(argv: list[str]) -> None:
    _, _, err = run([*argv, "--format", "ndjson"])
    assert "hunter2" not in err
    [warning] = [json.loads(line) for line in err.splitlines()]
    assert warning == {"code": "CODE", "context": LOGGED, "message": "w"}


def test_the_plain_warning_line_writes_no_dataclass_field() -> None:
    code, _, err = run(["warn", "--format", "plain"])
    assert code == 0
    assert "warning: CODE: w\n" in err and "hunter2" not in err


def test_the_ndjson_error_line_masks_a_dataclass_field() -> None:
    code, _, err = run(["fail", "--format", "ndjson"])
    assert code == 1
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"] == LOGGED


def test_the_plain_error_lines_mask_a_dataclass_field() -> None:
    code, _, err = run(["fail", "--format", "plain"])
    assert code == 1
    assert "hunter2" not in err
    assert f"  box: {MASKED}\n" in err
    assert f'  items: {{"box": "{MASKED}"}}\n' in err
    assert f"  outer: Outer(box={MASKED}, n=1)\n" in err
    assert "  custom: [REDACTED]\n" in err
    assert "  plain: Plain(name='b', n=1)\n" in err


def test_the_stdout_envelope_keeps_a_dataclass_as_its_repr() -> None:
    # stdout is not redacted by name (REQ-F-034)
    shown = "Box(name='b', password='hunter2')"
    _, out, _ = run(["warn", "--format", "json"])
    assert json.loads(out)["warnings"][0]["context"]["box"] == shown
    _, out, _ = run(["fail", "--format", "json"])
    assert json.loads(out)["error"]["context"]["box"] == shown


@pytest.mark.parametrize(
    ("make", "logged"),
    [
        # A field value's __repr__ is user code: the line is written, the value unprintable
        (lambda: {"noisy": Noisy("hunter2", Loud())}, "[UNPRINTABLE]"),
        # A field read raising leaves the fields unknown: the whole value is masked
        (lambda: {"unset": unset()}, "[REDACTED]"),
        (lambda: {"loop": loop()}, "Loop(password='[REDACTED]', me=...)"),
    ],
)
def test_a_dataclass_whose_user_code_raises_writes_its_line(make: Make, logged: str) -> None:
    code, _, err = run(["fail", "--format", "ndjson"], make)
    assert code == 1
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    assert list(line["error"]["context"].values()) == [logged]
