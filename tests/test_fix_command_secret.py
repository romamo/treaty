"""A handler ``treaty.Exit`` whose ``fix_command`` holds one of the run's secret values is
refused with ``INVALID_EXIT``, naming the field and not the value: redacted, the command
could no longer run (#685)."""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag

WORD = "sk_live_abcdef123456"


@dataclass(frozen=True, slots=True)
class TokenArgs:
    token: str = Flag(default="", secret=True, description="API token")
    quote: bool = Flag(default=False, description="Quote the token in the fix command")


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=["CONFLICT"])
    def exit_(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        fix = "probe exit --token " + args.token if args.quote else "probe exit"
        raise Exit.CONFLICT("taken", code="NAME_TAKEN", fix_command=fix)

    return app


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = make_app().run(
        ["exit", *argv, "--token-from-env", "PROBE_TOKEN"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"PROBE_TOKEN": WORD},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


def test_a_fix_command_holding_a_secret_is_refused_in_json() -> None:
    code, out, err = run("--quote")
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["code"] == "INVALID_EXIT"
    assert "fix_command" in error["message"]
    assert "Traceback" not in err
    assert code != 0


def test_a_fix_command_holding_a_secret_is_refused_in_plain() -> None:
    code, out, err = run("--quote", "--format", "plain")
    assert WORD not in out and WORD not in err
    assert "INVALID_EXIT" in out + err
    assert "Traceback" not in err
    assert code != 0


@pytest.mark.parametrize("formats", [[], ["--format", "plain"]])
def test_a_clean_fix_command_is_unchanged(formats: list[str]) -> None:
    code, out, err = run(*formats)
    assert code == 6
    assert "INVALID_EXIT" not in out + err
    if not formats:
        error = json.loads(out.splitlines()[-1])["error"]
        assert error["code"] == "NAME_TAKEN"
        assert error["fix_command"] == "probe exit"
