"""A handler's ``Exit.ARG_ERROR`` or ``ParseError`` has the run's secret values redacted
from its ``suggestion``, as from its message and context, in every format (#609)."""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag, ParseError

WORD = "sk_live_abcdef123456"


@dataclass(frozen=True, slots=True)
class TokenArgs:
    token: str = Flag(default="", secret=True, description="API token")
    hint: bool = Flag(default=True, description="Give a suggestion")


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=())
    def exit_(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        suggestion = f"try {args.token}" if args.hint else None
        raise Exit.ARG_ERROR("bad", suggestion=suggestion)

    @app.command("parse", description="Parse", danger_level="safe", exit_codes=())
    def parse(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        suggestion = f"try {args.token}" if args.hint else None
        raise ParseError("bad", suggestion=suggestion)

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


@pytest.mark.parametrize("command", ["exit", "parse"])
def test_the_suggestion_carries_no_secret_in_json(command: str) -> None:
    code, out, err = run([command])
    assert code == 1
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    assert error["suggestion"] == "try [REDACTED]"


@pytest.mark.parametrize("command", ["exit", "parse"])
def test_the_suggestion_carries_no_secret_in_plain(command: str) -> None:
    code, out, err = run([command, "--format", "plain"])
    assert code == 1 and "[REDACTED]" in err
    assert WORD not in out and WORD not in err


@pytest.mark.parametrize("command", ["exit", "parse"])
def test_no_suggestion_stays_none(command: str) -> None:
    # A None suggestion is not turned into text: the envelope falls back to fix_required
    _, out, _ = run([command, "--no-hint"])
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["suggestion"] == error["fix_required"]
