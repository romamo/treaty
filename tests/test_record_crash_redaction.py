"""A record whose ``__post_init__`` crashes never echoes its secret-named fields' values in
``HANDLER_CRASHED`` (#549), nor on stderr, where a handler logs its error or crashes past
its timeout (#557)"""

import io
import json
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from treaty import App, Batch, CliExit, Ctx, Exit, Item, NoArgs
from treaty._idempotency import IdempotencyKey, claim
from treaty._records import _spellings
from treaty._redact import LearnedSecrets, growing_replacer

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


@dataclass(frozen=True, slots=True)
class Exiting:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        sys.exit(f"token {self.api_token} of {self.user} rejected")


def test_a_record_calling_sys_exit_redacts_its_secret_fields() -> None:
    # SystemExit is no Exception, and HANDLER_CRASHED answers it too (#557)
    app = App("exits", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe", exit_codes=(),
                 stdin_records=Exiting)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["count"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 1
    assert SECRET not in out.getvalue() + err.getvalue()
    assert "SystemExit: token [REDACTED] of ann rejected" in err.getvalue()


def test_a_crashing_record_without_secret_fields_keeps_its_message() -> None:
    answer = crashed(["visits"], {"user": "ann", "page": SECRET}, "json")
    assert f"raised ValueError: page {SECRET} of ann is gone" in answer


@dataclass(frozen=True, slots=True)
class Chained:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        try:
            raise ValueError(f"token {self.api_token} of {self.user} too short")
        except ValueError as err:
            raise Exit.CONFLICT(f"{self.user} is revoked", code="TOKEN_REVOKED") from err


def caught_app() -> App:
    app = App("caught", version="1.0.0")

    @app.command("crash", description="Log a crash", danger_level="safe", exit_codes=(),
                 stdin_records=Login)  # fmt: skip
    def crash(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except ValueError as exc:
            ctx.log(f"skipped: {exc}")
        return {"count": 0}

    @app.command("exit", description="Log an Exit's cause", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Chained)  # fmt: skip
    def exit_(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except CliExit as exc:
            ctx.log(f"skipped: {exc.__cause__}")
        return {"count": 0}

    return app


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["crash", "exit"])
def test_a_handler_logging_a_failed_records_error_redacts_its_secret_fields(
    command: str, fmt: str
) -> None:
    # The handler's own ctx.log on stderr, as a secret argument's value is (#557)
    err = io.StringIO()
    code = caught_app().run(
        [command, "--format", fmt, "-v"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0
    assert SECRET not in err.getvalue()
    assert "skipped: token [REDACTED] of ann too short" in err.getvalue()


def test_a_handler_crashing_past_its_timeout_redacts_a_records_secret_fields(
    tmp_path: Path,
) -> None:
    # The late traceback of an abandoned mutating handler (#557)
    release = threading.Event()
    app = App("late", version="1.0.0", state_dir=tmp_path, default_timeout=0.2)

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Done:
        try:
            next(ctx.stdin_records)
        except ValueError as exc:
            release.wait(10)  # past the timeout, until the response is written
            raise RuntimeError(f"gave up: {exc}") from exc
        return Done(effect="revoked")

    out, err = io.StringIO(), io.StringIO()
    app.run(
        ["revoke", "--idempotency-key", "k1"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert json.loads(out.getvalue())["error"]["code"] == "TIMEOUT"
    release.set()
    # The late handler's thread holds the key until it wrote its traceback
    with claim(tmp_path, IdempotencyKey("k1"), wait_seconds=10):
        pass
    assert "Traceback" in err.getvalue()
    assert SECRET not in err.getvalue()
    assert "RuntimeError: gave up: token [REDACTED] of ann too short" in err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_mistyped_bool_secret_does_not_redact_every_true(fmt: str) -> None:
    # A boolean in a secret-named field fails RECORD_INVALID; its True is no secret, so a
    # later True the handler logs stays as it is (#569)
    app = App("flags", version="1.0.0")

    @app.command("scan", description="Scan logins", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def scan(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except CliExit as exc:
            ctx.log(f"skipped: {exc.message}")
        ctx.log("dry run is True")
        return {"count": 0}

    err = io.StringIO()
    code = app.run(
        ["scan", "--format", fmt, "-v"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": True}) + "\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0
    assert "skipped: line 1: 'api_token' expects a string" in err.getvalue()
    assert "dry run is True" in err.getvalue()


@pytest.mark.parametrize("token", [[None], {"a": None}, [True], [[True]], [False, None]])
def test_a_null_inside_a_mistyped_secret_does_not_redact_every_none(token: object) -> None:
    # A null item of a secret field's array or mapping is no secret either, as a null
    # value is none, nor is an array of nothing else and booleans, at any depth (#569)
    app = App("flags", version="1.0.0")

    @app.command("scan", description="Scan logins", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def scan(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except CliExit as exc:
            ctx.log(f"skipped: {exc.message}")
        ctx.log("previous run is None, [None], [True] [[True]] [False, None]")
        return {"count": 0}

    err = io.StringIO()
    code = app.run(
        ["scan", "-v"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": token}) + "\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0
    assert "skipped: line 1: 'api_token' expects a string" in err.getvalue()
    assert "previous run is None, [None], [True] [[True]] [False, None]" in err.getvalue()


@pytest.mark.parametrize("leaf", ["true", '"hunter22"'])
def test_a_deeply_nested_secret_value_fails_record_invalid(leaf: str) -> None:
    # Telling an array of only booleans from a secret walks it without recursion, so an
    # array nested deeper than the recursion limit still fails RECORD_INVALID (#569)
    app = App("flags", version="1.0.0")

    @app.command("scan", description="Scan logins", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def scan(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except CliExit as exc:
            ctx.log(f"skipped: {exc.message}")
        return {"count": 0}

    deep = "[" * 5000 + leaf + "]" * 5000
    err = io.StringIO()
    code = app.run(
        ["scan", "-v"],
        stdin=io.StringIO('{"user": "ann", "api_token": ' + deep + "}\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0, err.getvalue()
    assert "skipped: line 1: 'api_token' expects a string" in err.getvalue()


def test_a_parsed_secret_array_holding_itself_is_walked_once() -> None:
    # A scalar's parse= may build an array that holds itself; its spellings still end (#569)
    looped: list[object] = [True]
    looped.append(looped)
    assert _spellings(looped) == set()


def scan_logging(token_json: str, fmt: str, logged: str) -> str:
    """Stderr of a handler that catches its record's RECORD_INVALID and logs ``logged``"""
    app = App("flags", version="1.0.0")

    @app.command("scan", description="Scan logins", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def scan(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        try:
            next(ctx.stdin_records)
        except CliExit as exc:
            ctx.log(f"skipped: {exc.message}")
        ctx.log(logged)
        return {"count": 0}

    err = io.StringIO()
    code = app.run(
        ["scan", "--format", fmt, "-v"],
        stdin=io.StringIO('{"user": "ann", "api_token": ' + token_json + "}\n"),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0, err.getvalue()
    assert "skipped: line 1: 'api_token' expects a string" in err.getvalue()
    return err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize(
    "token",
    [[["hunter2222"]], [{"key": "hunter2222"}], {"a": [["hunter2222"]]}, [[[["hunter2222"]]]]],
)
def test_a_secret_nested_at_any_depth_is_redacted_alone(token: object, fmt: str) -> None:
    # An inner value of a secret field's nested arrays and mappings, quoted alone (#577)
    err = scan_logging(json.dumps(token), fmt, "inner value hunter2222 seen")
    assert "hunter2222" not in err
    assert "inner value [REDACTED] seen" in err


def test_a_secret_nested_past_the_recursion_limit_is_redacted_alone() -> None:
    # The walk reaching the inner value needs no recursion (#577)
    deep = "[" * 5000 + '"hunter2222"' + "]" * 5000
    err = scan_logging(deep, "json", "inner value hunter2222 seen")
    assert "hunter2222" not in err


def test_a_parsed_secret_holding_itself_learns_its_inner_value() -> None:
    # A scalar's parse= may build a value that holds itself; the walk ends (#577)
    looped: list[object] = [["hunter2222"]]
    looped.append(looped)
    assert "hunter2222" in _spellings(looped)
    mapping: dict[str, object] = {"inner": [{"k": "hunter2222"}]}
    mapping["self"] = mapping
    assert "hunter2222" in _spellings(mapping)


def test_a_redactor_made_before_a_record_fails_redacts_its_secrets_after() -> None:
    # A held handler thread's redactor is made before the handler reads a record (#557)
    learned = LearnedSecrets()
    redact = growing_replacer({"pin-1234"}, learned)
    assert redact(f"pin-1234 {SECRET}") == f"[REDACTED] {SECRET}"
    learned.update({SECRET})
    assert redact(f"pin-1234 {SECRET}") == "[REDACTED] [REDACTED]"
