"""The text fields of an error built from user code, ``suggestion``, ``detail`` and
``fix_required``, have the run's secret values redacted, as its message and context do,
on a handler's ``treaty.Exit``, a handler's ``InputRequired``, and an exec_fallback
``ParseError`` or ``InputRequired``, in every format (#624)."""

import io
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag, ParseError
from treaty._prompt import InputRequired

WORD = "sk_live_abcdef123456"
FIELDS = ("suggestion", "detail", "fix_required")


@dataclass(frozen=True, slots=True)
class TokenArgs:
    token: str = Flag(default="", secret=True, description="API token")
    field: str = Flag(default="suggestion", description="The field that carries the token")


@dataclass(frozen=True, slots=True)
class Event:
    n: int


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=["PRECONDITION"])
    def exit_(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.PRECONDITION("blocked", **{args.field: f"try {args.token}"})

    @app.command("input", description="Input", danger_level="safe", exit_codes=())
    def input_(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise InputRequired("NEEDS_ANSWER", "need", suggestion=f"try {args.token}", context={})

    @app.command(
        "confirm", description="Confirm", danger_level="safe", exit_codes=(), interactive=True
    )
    def confirm(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.confirm(f"use {args.token}?")
        return {}

    @app.command(
        "stream",
        description="Stream",
        danger_level="safe",
        exit_codes=(),
        streaming=True,
        timeout=None,
        interactive=True,
    )
    def stream(args: TokenArgs, ctx: Ctx) -> Iterator[Event]:
        yield Event(1)
        ctx.confirm(f"use {args.token}?")

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = make_app().run(
        [*argv, "--token-from-env", "PROBE_TOKEN"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"PROBE_TOKEN": WORD},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("field", FIELDS)
def test_an_exit_field_carries_no_secret_in_json(field: str) -> None:
    code, out, err = run(["exit", "--field", field])
    assert code != 0
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["code"] == "PRECONDITION"
    assert error[field] == "try [REDACTED]"


@pytest.mark.parametrize("field", FIELDS)
def test_an_exit_field_carries_no_secret_in_plain(field: str) -> None:
    code, out, err = run(["exit", "--field", field, "--format", "plain"])
    assert code != 0
    assert WORD not in out and WORD not in err


def test_an_exit_without_the_fields_leaves_them_missing() -> None:
    out = io.StringIO()
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=["PRECONDITION"])
    def exit_(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.PRECONDITION("blocked")

    app.run(["exit"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False)
    error = json.loads(out.getvalue().splitlines()[-1])["error"]
    assert error.get("detail") is None and error.get("fix_required") is None


def test_a_handler_input_required_carries_no_secret_in_json() -> None:
    code, out, err = run(["input"])
    assert code == 4
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["suggestion"] == error["fix_required"] == "try [REDACTED]"


def test_a_handler_input_required_carries_no_secret_in_plain() -> None:
    code, out, err = run(["input", "--format", "plain"])
    assert code == 4 and "[REDACTED]" in err
    assert WORD not in out and WORD not in err


def test_a_prompt_off_a_terminal_carries_no_secret_in_json() -> None:
    # ctx.confirm's question goes into the message and context; its own suggestion stays
    code, out, err = run(["confirm"])
    assert code == 4
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["context"]["prompt"] == "use [REDACTED]?"
    assert error["suggestion"] == "pass --yes to confirm"


def test_a_prompt_off_a_terminal_carries_no_secret_in_plain() -> None:
    code, out, err = run(["confirm", "--format", "plain"])
    assert code == 4 and "[REDACTED]" in err
    assert WORD not in out and WORD not in err


@pytest.mark.parametrize("formats", [[], ["--format", "plain"]])
def test_a_streamed_prompt_off_a_terminal_carries_no_secret(formats: list[str]) -> None:
    code, out, err = run(["stream", *formats])
    assert code == 4 and "[REDACTED]" in out + err
    assert WORD not in out and WORD not in err


class FallbackRaises:
    def __init__(self, raised: str) -> None:
        self.raised = raised

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        suggestion = f"try {payload['password']}"
        if self.raised == "input":
            raise InputRequired("NEEDS_ANSWER", "need", suggestion=suggestion, context={})
        raise ParseError("bad", suggestion=suggestion)


def fallback_run(raised: str, *formats: str) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=FallbackRaises(raised)).run(
        ["exec", *formats],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("raised", ["parse", "input"])
def test_an_exec_fallback_suggestion_carries_no_secret_in_json(raised: str) -> None:
    out, err = fallback_run(raised)
    assert WORD not in out and WORD not in err
    assert json.loads(out)["error"]["suggestion"] == "try [REDACTED]"


@pytest.mark.parametrize("raised", ["parse", "input"])
def test_an_exec_fallback_suggestion_carries_no_secret_in_plain(raised: str) -> None:
    out, err = fallback_run(raised, "--format", "plain")
    assert WORD not in out and WORD not in err
