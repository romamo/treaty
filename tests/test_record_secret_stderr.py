"""A handler that logs a valid ``stdin_records=`` record's secret-named field never prints
its value on stderr, as a secret argument's value logged the same way is redacted (#565)"""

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


@dataclass(frozen=True, slots=True)
class Done:
    effect: str


def login_app() -> App:
    app = App("logins", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe", exit_codes=(),
                 stdin_records=Login)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        n = 0
        for record in ctx.stdin_records:
            ctx.log(f"token of {record.user}: {record.api_token}")
            n += 1
        return {"count": n}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        items = []
        for record in ctx.stdin_records:
            ctx.log(f"token of {record.user}: {record.api_token}")
            items.append(Item(record.user, Done(effect="deleted")))
        return Batch(items)

    return app


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_a_handler_logging_a_valid_records_secret_field_redacts_it(command: str, fmt: str) -> None:
    # Lazy streaming (inside the handler) and a Batch's read-ahead alike
    err = io.StringIO()
    code = login_app().run(
        [command, "--format", fmt, "-v"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0
    assert SECRET not in err.getvalue()
    assert "token of ann: [REDACTED]" in err.getvalue()
