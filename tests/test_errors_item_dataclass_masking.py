"""A dataclass in an ``errors`` item's context has its credential-named fields masked on
the stderr lines, as one in the error's own context is (REQ-F-034, #745, #752). The
``--format json`` envelope on stdout keeps the item's values: stdout is not redacted by
name."""

import io
import json
from dataclasses import dataclass
from typing import Any

import pytest

from treaty import App, Ctx, Flag, ParseError

WORD = "hunter2"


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


def first() -> ParseError:
    return ParseError(
        "first",
        context={
            "box": Box("b", WORD),
            "items": [{"box": Box("b", WORD)}],
            "outer": Outer(Box("b", WORD), 1),
        },
    )


@dataclass(frozen=True, slots=True)
class Collected:
    layout: str = Flag(default="json", description="Format")

    def __post_init__(self) -> None:
        raise ParseError.combine([first(), ParseError("second", context={"plain": Plain("b", 1)})])


@dataclass(frozen=True, slots=True)
class Single:
    layout: str = Flag(default="json", description="Format")

    def __post_init__(self) -> None:
        raise first()


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("collected", description="Collected", danger_level="safe", exit_codes=())
    def collected(args: Collected, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("single", description="Single", danger_level="safe", exit_codes=())
    def single(args: Single, ctx: Ctx) -> dict[str, bool]:
        return {}

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = probe_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


MASKED = "Box(name='b', password='[REDACTED]')"
LOGGED = {"box": MASKED, "items": [{"box": MASKED}], "outer": f"Outer(box={MASKED}, n=1)"}
SHOWN_BOX = f"Box(name='b', password='{WORD}')"
SHOWN = {
    "box": SHOWN_BOX,
    "items": [{"box": SHOWN_BOX}],
    "outer": f"Outer(box={SHOWN_BOX}, n=1)",
}


def ndjson_error(command: str) -> Any:
    code, out, err = run([command, "--format", "ndjson"])
    assert code == 2 and out == ""
    assert WORD not in err
    [line] = [json.loads(line) for line in err.splitlines()]
    return line["error"]


def test_issue_repro_a_collected_item_s_dataclass_is_masked_on_the_ndjson_line() -> None:
    error = ndjson_error("collected")
    assert error["errors"] == [
        {"context": LOGGED, "message": "First."},
        {"context": {"plain": "Plain(name='b', n=1)"}, "message": "Second."},
    ]


def test_a_single_error_s_item_dataclass_is_masked_on_the_ndjson_line() -> None:
    error = ndjson_error("single")
    assert error["context"] == LOGGED
    assert error["errors"] == [{"context": LOGGED, "message": "First."}]


@pytest.mark.parametrize("command", ["collected", "single"])
def test_the_plain_error_lines_write_no_dataclass_field(command: str) -> None:
    code, _, err = run([command, "--format", "plain"])
    assert code == 2
    assert WORD not in err


def test_the_stdout_envelope_keeps_each_item_s_dataclass_as_its_repr() -> None:
    _, out, _ = run(["collected", "--format", "json"])
    error = json.loads(out)["error"]
    assert error["errors"] == [
        {"context": SHOWN, "message": "First."},
        {"context": {"plain": "Plain(name='b', n=1)"}, "message": "Second."},
    ]
    assert "_logged" not in out
    _, out, _ = run(["single", "--format", "json"])
    error = json.loads(out)["error"]
    assert error["context"] == SHOWN
    assert error["errors"] == [{"context": SHOWN, "message": "First."}]
