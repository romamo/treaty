"""A record whose ``__post_init__`` crashes never echoes its secret-named fields' values in
``HANDLER_CRASHED`` (#549)"""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Batch, Ctx, Item, NoArgs

SECRET = "tok-9f8e7d6c5b4a"


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise ValueError(f"token {self.api_token} of {self.user} too short")


@dataclass(frozen=True, slots=True)
class Visit:
    user: str
    page: str

    def __post_init__(self) -> None:
        raise ValueError(f"page {self.page} of {self.user} is gone")


@dataclass(frozen=True, slots=True)
class Done:
    effect: str


def login_app() -> App:
    app = App("logins", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe", exit_codes=(),
                 stdin_records=Login)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        return Batch([Item(r.user, Done(effect="revoked")) for r in ctx.stdin_records])

    @app.command("visits", description="Count visits", danger_level="safe", exit_codes=(),
                 stdin_records=Visit)  # fmt: skip
    def visits(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    return app


def crashed(argv: list[str], record: dict[str, str], fmt: str) -> str:
    """The ``HANDLER_CRASHED`` answer as written, without the stderr traceback"""
    out, err = io.StringIO(), io.StringIO()
    code = login_app().run(
        [*argv, "--format", fmt],
        stdin=io.StringIO(json.dumps(record) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 1
    if fmt == "json":
        envelope = json.loads(out.getvalue())
        assert envelope["error"]["code"] == "HANDLER_CRASHED"
        return json.dumps(envelope["error"])
    _, marker, answer = err.getvalue().partition("logins: HANDLER_CRASHED: ")
    assert marker
    return answer


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_a_crashing_record_redacts_its_secret_fields(fmt: str, command: str) -> None:
    # Lazy streaming (inside the handler) and a Batch's read-ahead alike
    answer = crashed([command], {"user": "ann", "api_token": SECRET}, fmt)
    assert SECRET not in answer
    assert "raised ValueError: token [REDACTED] of ann too short" in answer  # the rest stays


@pytest.mark.parametrize("command", ["count", "revoke"])
def test_a_crashing_record_redacts_its_secret_fields_from_the_traceback(command: str) -> None:
    # As a secret argument's value is: stderr holds the traceback whatever the format
    err = io.StringIO()
    login_app().run(
        [command, "--format", "json"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert "Traceback" in err.getvalue()
    assert SECRET not in err.getvalue()
    assert "ValueError: token [REDACTED] of ann too short" in err.getvalue()


def test_a_short_secret_does_not_blank_unrelated_text() -> None:
    # A one-letter token would replace every "o" in the message; it is left as it is
    answer = crashed(["count"], {"user": "ann", "api_token": "o"}, "json")
    assert "raised ValueError: token o of ann too short" in answer


def test_a_crashing_record_without_secret_fields_keeps_its_message() -> None:
    answer = crashed(["visits"], {"user": "ann", "page": SECRET}, "json")
    assert f"raised ValueError: page {SECRET} of ann is gone" in answer
