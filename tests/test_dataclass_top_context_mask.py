"""A dataclass in the top-level context of a ``ParseError`` from an args ``__post_init__``,
a handler's ``Exit.ARG_ERROR``, or an ``InputRequired`` has its credential-named fields
masked on the ``--format ndjson`` and ``plain`` stderr error lines, a namedtuple inside it
included; the ``--format json`` envelope keeps its text (REQ-F-034, #783). The stderr form
is #748's ``ErrorDetail._logged``; an ``errors`` item's own context is #752's."""

import io
import json
from dataclasses import dataclass
from typing import NamedTuple

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs, ParseError
from treaty._prompt import InputRequired


class Pair(NamedTuple):
    token: str
    n: int


@dataclass
class Creds:
    password: str
    pair: Pair


def context() -> dict[str, object]:
    return {"c": Creds("hunter2", Pair("hunter2", 1))}


SHOWN = "Creds(password='hunter2', pair=Pair(token='hunter2', n=1))"
MASKED = "Creds(password='[REDACTED]', pair=Pair(token='[REDACTED]', n=1))"


@dataclass(frozen=True, slots=True)
class Refusing:
    n: int = Flag(default=0, description="N")

    def __post_init__(self) -> None:
        raise ParseError("bad", context=context())


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("check", description="Check", danger_level="safe", exit_codes=())
    def check(args: Refusing, ctx: Ctx) -> dict[str, int]:
        return {"n": args.n}

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=())
    def exit_(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        raise Exit.ARG_ERROR("bad", context=context())

    @app.command("input", description="Input", danger_level="safe", exit_codes=())
    def input_(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        raise InputRequired("INPUT_REQUIRED", "need", suggestion="pass --x", context=context())

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = make_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


COMMANDS = [("check", 2), ("exit", 1), ("input", 4)]


@pytest.mark.parametrize(("name", "exit_code"), COMMANDS)
def test_issue_repro_the_ndjson_error_line_masks_a_dataclass_field(
    name: str, exit_code: int
) -> None:
    code, out, err = run([name, "--format", "ndjson"])
    assert code == exit_code
    assert out == ""
    [line] = [json.loads(line) for line in err.splitlines()]
    assert line["error"]["context"] == {"c": MASKED}
    # An args ParseError's errors item repeats the context: that item is #752's
    line["error"].pop("errors", None)
    assert "hunter2" not in json.dumps(line)


@pytest.mark.parametrize(("name", "exit_code"), COMMANDS)
def test_the_plain_error_lines_mask_a_dataclass_field(name: str, exit_code: int) -> None:
    code, out, err = run([name, "--format", "plain"])
    assert code == exit_code
    assert "hunter2" not in out and "hunter2" not in err
    assert f"  c: {MASKED}\n" in err


@pytest.mark.parametrize(("name", "exit_code"), COMMANDS)
def test_the_json_envelope_keeps_a_dataclass_as_its_repr(name: str, exit_code: int) -> None:
    # stdout is not redacted by name (REQ-F-034)
    code, out, _ = run([name, "--format", "json"])
    assert code == exit_code
    assert json.loads(out)["error"]["context"] == {"c": SHOWN}
