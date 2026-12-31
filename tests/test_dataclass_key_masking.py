"""A dataclass used as a mapping key in a warning's or an error's context has its
credential-named fields masked on the stderr log layer, as a dataclass value is there
(REQ-F-034, #770)."""

import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

import pytest

from treaty import App, Ctx, NoArgs, ParseError


@dataclass(frozen=True)
class Box:
    name: str
    password: str


@dataclass(frozen=True)
class Outer:
    box: Box
    n: int


@dataclass(frozen=True)
class Plain:
    name: str
    n: int


@dataclass(frozen=True)
class Custom:
    password: str

    def __repr__(self) -> str:
        return f"<Custom {self.password}>"


@dataclass(eq=False, slots=True)
class Unset:
    password: str


class Loud:
    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@dataclass(frozen=True)
class Noisy:
    password: str
    loud: Loud


class Color(Enum):
    RED = "red"


def unset() -> Unset:
    value = Unset("hunter2")
    del value.password
    return value


MASKED = "Box(name='b', password='[REDACTED]')"
# The value under a key whose text names a credential is masked by that name, as before
R = "[REDACTED]"


def context() -> dict[str, object]:
    return {
        "m": {Box("b", "hunter2"): 1},
        "nested": {"inner": {Box("b", "hunter2"): 1}},
        "items": [{Box("b", "hunter2"): 1}],
        "outer": {Outer(Box("b", "hunter2"), 1): 1},
        "custom": {Custom("hunter2"): 1},
    }


LOGGED = {
    "m": {MASKED: R},
    "nested": {"inner": {MASKED: R}},
    "items": [{MASKED: R}],
    "outer": {f"Outer(box={MASKED}, n=1)": R},
    "custom": {"[REDACTED]": 1},
}


Make = Callable[[], dict[str, object]]


def app_for(build: Make) -> App:
    app = App("probe", version="1.0.0")

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        ctx.warn("CODE", "w", **build())
        return {"n": 1}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        raise ParseError("bad", context=build())

    return app


def run(argv: list[str], make: Make = context) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = app_for(make).run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


def test_issue_repro_the_ndjson_warning_line_masks_a_dataclass_key() -> None:
    _, _, err = run(["warn", "--format", "ndjson"])
    assert "hunter2" not in err
    [warning] = [json.loads(line) for line in err.splitlines()]
    assert warning == {"code": "CODE", "context": LOGGED, "message": "w"}


def test_the_ndjson_error_line_masks_a_dataclass_key() -> None:
    code, _, err = run(["fail", "--format", "ndjson"])
    assert code == 1
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"] == LOGGED


def test_the_plain_error_lines_mask_a_dataclass_key() -> None:
    code, _, err = run(["fail", "--format", "plain"])
    assert code == 1
    assert "hunter2" not in err
    assert f'  m: {{"{MASKED}": "{R}"}}\n' in err
    assert '  custom: {"[REDACTED]": 1}\n' in err


def test_two_keys_that_mask_alike_stay_distinct() -> None:
    def make() -> dict[str, object]:
        return {
            "m": {Box("b", "hunter2"): 1, Box("b", "swordfish"): 2},
            "c": {Custom("hunter2"): 1, Custom("swordfish"): 2},
        }

    _, _, err = run(["fail", "--format", "ndjson"], make)
    assert "hunter2" not in err and "swordfish" not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"] == {
        "m": {MASKED: R, f"{MASKED}#2": R},
        "c": {"[REDACTED]": 1, "[REDACTED]#2": 2},
    }


def test_a_key_with_nothing_to_hide_prints_as_before() -> None:
    def make() -> dict[str, object]:
        return {"m": {"s": 1, 2: 2, Color.RED: 3, Plain("b", 1): 4}}

    _, _, err = run(["fail", "--format", "ndjson"], make)
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"]["m"] == {
        "s": 1,
        "2": 2,
        "Color.RED": 3,
        "Plain(name='b', n=1)": 4,
    }


@pytest.mark.parametrize(
    ("make", "logged"),
    [
        # A field read raising leaves the fields unknown: the whole key is masked
        (lambda: {"m": {unset(): 1}}, "[REDACTED]"),
        # A field value's __repr__ is user code: the line is written, the key unprintable
        (lambda: {"m": {Noisy("hunter2", Loud()): 1}}, "[UNPRINTABLE]"),
    ],
)
def test_a_key_whose_user_code_raises_writes_its_line(make: Make, logged: str) -> None:
    code, _, err = run(["fail", "--format", "ndjson"], make)
    assert code == 1
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"] == {"m": {logged: 1}}


@pytest.mark.parametrize("argv", [["warn"], ["fail"]])
def test_the_stdout_envelope_keeps_a_dataclass_key_as_its_repr(argv: list[str]) -> None:
    # stdout is not redacted by name (REQ-F-034)
    _, out, _ = run([*argv, "--format", "json"])
    envelope = json.loads(out)
    shown = envelope["warnings"][0] if argv == ["warn"] else envelope["error"]
    assert shown["context"]["m"] == {"Box(name='b', password='hunter2')": 1}
