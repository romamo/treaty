"""A ``ParseError`` from a handler, a stream, or a resource's ``acquire`` is reported as
VALIDATION_AFTER_START with the run's secret values redacted from its message and context,
as a handler's ``Exit.ARG_ERROR`` is (#606)."""

import io
import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Self

import pytest

from treaty import App, Ctx, External, Flag, ParseError
from treaty._prompt import InputRequired

WORD = "sk_live_abcdef123456"


@dataclass(frozen=True, slots=True)
class Held:
    token: str


@dataclass(frozen=True, slots=True)
class TokenArgs:
    token: str = Flag(default="", secret=True, description="API token")
    external: bool = Flag(default=False, description="Put treaty.External in the context")


@dataclass(frozen=True, slots=True)
class Client:
    @classmethod
    def acquire(cls, args: TokenArgs, ctx: Ctx) -> Self:
        raise ParseError(f"token {args.token} is refused", context={"token": args.token})


def refusal(args: TokenArgs) -> ParseError:
    if args.external:
        return ParseError("bad", context={"output": External(args.token)})
    context: dict[str, object] = {
        "token": args.token,
        "nested": {"list": [args.token], "held": Held(args.token)},
    }
    return ParseError(f"token {args.token} is refused", context=context)


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise refusal(args)

    @app.command("tail", description="Tail", danger_level="safe", exit_codes=(), streaming=True)
    def tail(args: TokenArgs, ctx: Ctx) -> Iterator[dict[str, int]]:
        yield {"n": 1}
        raise refusal(args)

    @app.command("use", description="Use", danger_level="safe", exit_codes=())
    def use(args: TokenArgs, ctx: Ctx, client: Client) -> dict[str, bool]:
        return {"ok": True}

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


@pytest.mark.parametrize("command", ["fail", "tail", "use"])
def test_a_parse_error_after_start_never_writes_a_secret(command: str) -> None:
    code, out, err = run([command])
    assert code == 1
    assert WORD not in out and WORD not in err
    error = json.loads(out.splitlines()[-1])["error"]
    assert error["code"] == "VALIDATION_AFTER_START" and error["phase"] == "execution"
    assert error["message"].startswith("Token ") and "[REDACTED]" in error["message"]
    assert error["context"]["token"] == "[REDACTED]"


@pytest.mark.parametrize("command", ["fail", "tail"])
def test_a_nested_secret_in_the_context_is_redacted(command: str) -> None:
    _, out, _ = run([command])
    nested = json.loads(out.splitlines()[-1])["error"]["context"]["nested"]
    assert nested["list"] == ["[REDACTED]"]
    assert WORD not in json.dumps(nested) and "[REDACTED]" in json.dumps(nested["held"])


@pytest.mark.parametrize("command", ["fail", "use"])
def test_plain_output_carries_no_secret(command: str) -> None:
    code, out, err = run([command, "--format", "plain"])
    assert code == 1 and "VALIDATION_AFTER_START" in out + err
    assert WORD not in out and WORD not in err


@pytest.mark.parametrize("command", ["fail", "tail"])
def test_external_in_the_context_is_still_refused(command: str) -> None:
    code, out, _ = run([command, "--external"])
    assert code == 1
    assert json.loads(out.splitlines()[-1])["error"]["code"] == "INVALID_EXIT"


class UnprintableInt(int):
    def __str__(self) -> str:
        raise ValueError("no text")

    __repr__ = __str__


class UnprintableFloat(float):
    def __str__(self) -> str:
        raise ValueError("no text")

    __repr__ = __str__


@pytest.mark.parametrize(
    ("context", "written"),
    [
        ({1: "a", "1": "b"}, {"1": "a", "1#2": "b"}),
        # Written as True and None, so no JSON spelling collides with them (#825)
        ({True: 1, "true": 2}, {"True": 1, "true": 2}),
        ({None: 1, "null": 2}, {"None": 1, "null": 2}),
        ({True: 1, "True": 2}, {"True": 1, "True#2": 2}),
    ],
    ids=["int", "bool", "none", "bool-text"],
)
@pytest.mark.parametrize(
    ("raised", "exit_code", "error_code"),
    [(ParseError, 1, "VALIDATION_AFTER_START"), (InputRequired, 4, "NEEDS_ANSWER")],
    ids=["parse-error", "input-required"],
)
def test_keys_written_as_the_same_text_are_both_written(
    context: dict[object, object],
    written: dict[str, object],
    raised: type[Exception],
    exit_code: int,
    error_code: str,
) -> None:
    # Each entry stays, under a key of its own, in the envelope and on the plain line (#681),
    # which write a key by its text, so only a key written as the same text is suffixed (#825)
    code, out, _ = run_raising(raised, context)
    assert code == exit_code
    error = json.loads(out.splitlines()[-1], object_pairs_hook=distinct)["error"]
    assert error["code"] == error_code
    assert error["context"] == written
    code, _, err = run_raising(raised, context, "--format", "plain")
    assert code == exit_code
    assert [f"  {k}: {v}" for k, v in written.items()] == err.splitlines()[1:3]


@pytest.mark.parametrize(
    ("context", "written", "line"),
    [
        (
            {"outer": {True: 1, "true": 2}},
            {"outer": {"True": 1, "true#2": 2}},
            '  outer: {"true": 1, "true#2": 2}',
        ),
        (
            {"outer": {None: 1, "null": 2}},
            {"outer": {"None": 1, "null#2": 2}},
            '  outer: {"null": 1, "null#2": 2}',
        ),
        (
            {"outer": [{True: 1, "true": 2}]},
            {"outer": [{"True": 1, "true#2": 2}]},
            '  outer: {"true": 1, "true#2": 2}',
        ),
    ],
    ids=["bool", "none", "in-list"],
)
@pytest.mark.parametrize(
    ("raised", "exit_code", "error_code"),
    [(ParseError, 1, "VALIDATION_AFTER_START"), (InputRequired, 4, "NEEDS_ANSWER")],
    ids=["parse-error", "input-required"],
)
def test_nested_keys_written_as_the_same_json_text_are_both_written(
    context: dict[object, object],
    written: dict[str, object],
    line: str,
    raised: type[Exception],
    exit_code: int,
    error_code: str,
) -> None:
    # Below the top level the plain line writes True as true and None as null, as
    # json.dumps does, so a "true" or "null" beside it is suffixed there too (#825)
    code, out, _ = run_raising(raised, context)
    assert code == exit_code
    error = json.loads(out.splitlines()[-1], object_pairs_hook=distinct)["error"]
    assert error["code"] == error_code
    assert error["context"] == written
    code, _, err = run_raising(raised, context, "--format", "plain")
    assert code == exit_code
    assert err.splitlines()[1] == line


def run_raising(
    raised: type[Exception], context: dict[object, object], *argv: str
) -> tuple[int, str, str]:
    """Run a command that raises ``raised`` with ``context`` while a secret flag is set"""
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        if raised is InputRequired:
            raise InputRequired("NEEDS_ANSWER", "need", suggestion="pass --yes", context=context)
        raise ParseError("bad", context=context)  # type: ignore[arg-type]

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["fail", "--token-from-env", "PROBE_TOKEN", *argv],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"PROBE_TOKEN": WORD},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


def distinct(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """A JSON object's entries, refusing a key written twice, which json.loads would drop"""
    keys = [k for k, _ in pairs]
    assert len(keys) == len(set(keys)), keys
    return dict(pairs)


@pytest.mark.parametrize("key", [UnprintableInt(3), UnprintableFloat(3.5)], ids=["int", "float"])
def test_a_number_key_whose_str_raises_is_unprintable(key: object) -> None:
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: TokenArgs, ctx: Ctx) -> dict[str, bool]:
        raise ParseError("bad", context={key: 1})  # type: ignore[dict-item]

    out = io.StringIO()
    code = app.run(["fail"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={})
    assert code == 1
    error = json.loads(out.getvalue().splitlines()[-1])["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    assert error["context"] == {"[UNPRINTABLE]": 1}
