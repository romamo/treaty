"""A handler that logs a valid ``stdin_records=`` record's secret-named field never prints
its value on stderr, as a secret argument's value logged the same way is redacted (#565)"""

import io
import json
import time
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

    @app.command("later", description="Log every token at the end", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def later(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        records = list(ctx.stdin_records)
        for record in records:
            ctx.log(f"token of {record.user}: {record.api_token}")
        return {"count": len(records)}

    @app.command("tally", description="Log a line per login", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def tally(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        n = 0
        for record in ctx.stdin_records:
            ctx.log(f"seen {record.user}")
            n += 1
        return {"count": n}

    return app


def run(command: str, fmt: str, logins: list[dict[str, str]]) -> str:
    err = io.StringIO()
    code = login_app().run(
        [command, "--format", fmt, "-v"],
        stdin=io.StringIO("".join(json.dumps(login) + "\n" for login in logins)),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0
    return err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_a_handler_logging_a_valid_records_secret_field_redacts_it(command: str, fmt: str) -> None:
    # Lazy streaming (inside the handler) and a Batch's read-ahead alike
    err = run(command, fmt, [{"user": "ann", "api_token": SECRET}])
    assert SECRET not in err
    assert "token of ann: [REDACTED]" in err


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_records_secret_logged_after_later_records_were_read_is_redacted(fmt: str) -> None:
    # The handler keeps every record and logs them once the input ended
    tokens = [f"tok-{n:04d}-9f8e7d6c5b4a" for n in range(3)]
    err = run("later", fmt, [{"user": f"u{n}", "api_token": t} for n, t in enumerate(tokens)])
    for n, token in enumerate(tokens):
        assert token not in err
        assert f"token of u{n}: [REDACTED]" in err


def _seconds(records: int) -> float:
    """The fastest of three runs of ``tally`` over ``records`` logins, each its own token"""
    logins = [{"user": f"u{n}", "api_token": f"tok-{n:08d}-{'x' * 20}"} for n in range(records)]
    best = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        run("tally", "json", logins)
        best = min(best, time.perf_counter() - started)
    return best


def test_redacting_many_records_secrets_stays_near_linear() -> None:
    # One log line per record, none holding a secret: each line's redaction must not cost
    # more as more records' secrets are known. Linear is a ratio near 8, quadratic near 64
    small, large = _seconds(500), _seconds(4000)
    assert large / small < 24, f"500 records {small:.3f}s, 4000 records {large:.3f}s"
