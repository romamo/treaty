"""The ``hint`` of a handler's ``AuthFailure`` or ``TraversalStopped``, and an
``AuthFailure``'s ``required_permission``, have the run's secret values redacted, as
the same envelope's suggestion, detail and fix_required do (#624, #679)."""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Flag
from treaty._auth import AuthFailure
from treaty._walk import TraversalStopped

WORD = "sk_live_abcdef123456"


@dataclass(frozen=True, slots=True)
class TokenArgs:
    token: str = Flag(default="", secret=True, description="API token")


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("auth", description="Auth", danger_level="safe", exit_codes=["AUTH_REQUIRED"])
    def auth(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise AuthFailure(
            "AUTH_REQUIRED",
            "refused",
            code="UNAUTHENTICATED",
            context={},
            fix_required="log in",
            hint=f"log in with {args.token}",
            required_permission=f"scope:{args.token}",
        )

    @app.command("walk", description="Walk", danger_level="safe", exit_codes=["PRECONDITION"])
    def walk(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise TraversalStopped(
            "stopped", code="DEPTH_EXCEEDED", context={}, hint=f"retry with {args.token}"
        )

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


@pytest.mark.parametrize(
    ("command", "hint"),
    [("auth", "log in with [REDACTED]"), ("walk", "retry with [REDACTED]")],
)
def test_a_handler_hint_carries_no_secret_in_json(command: str, hint: str) -> None:
    code, out, err = run([command, "--format", "json"])
    assert code != 0
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["hint"] == hint


def test_a_handler_required_permission_carries_no_secret_in_json() -> None:
    _, out, err = run(["auth", "--format", "json"])
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["required_permission"] == "scope:[REDACTED]"


@pytest.mark.parametrize("command", ["auth", "walk"])
def test_a_handler_hint_carries_no_secret_in_plain(command: str) -> None:
    code, out, err = run([command, "--format", "plain"])
    assert code != 0
    assert WORD not in out and WORD not in err
