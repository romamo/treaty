"""The ``--format ndjson`` error line on stderr masks a credential-named key in each
``errors`` item's context, at any depth, as it masks the error's own context (REQ-F-034,
#737). The envelope on stdout keeps the item's values: stdout is not redacted by name."""

import io
import json
from dataclasses import dataclass
from typing import Any

from treaty import App, Ctx, Flag, NoArgs, ParseError

WORD = "hunter2"
MASKED = "[REDACTED]"


@dataclass(frozen=True, slots=True)
class Refused:
    layout: str = Flag(default="json", description="Format")

    def __post_init__(self) -> None:
        raise ParseError("bad", context={"password": WORD, "n": {"token": WORD}, "plain": "ok"})


@dataclass(frozen=True, slots=True)
class Collected:
    layout: str = Flag(default="json", description="Format")

    def __post_init__(self) -> None:
        raise ParseError.combine(
            [ParseError("first", context={"api_key": WORD}), ParseError("second")]
        )


@dataclass(frozen=True, slots=True)
class Code:
    value: str


def parse_code(text: str) -> Code:
    raise ParseError("refused", context={"secret": text})


@dataclass(frozen=True, slots=True)
class TwoCodes:
    first: Code = Flag(description="A code")
    second: Code = Flag(description="Another code")


@dataclass(frozen=True, slots=True)
class Settings:
    retries: int = Flag(default=3, description="Retries")


def probe_app() -> App:
    app = App("probe", version="1.0.0", settings=Settings)
    app.scalar(Code, parse=parse_code)

    @app.command("refused", description="Refused", danger_level="safe", exit_codes=())
    def refused(args: Refused, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("collected", description="Collected", danger_level="safe", exit_codes=())
    def collected(args: Collected, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("two", description="Two", danger_level="safe", exit_codes=())
    def two(args: TwoCodes, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("show", description="Show", danger_level="safe", exit_codes=())
    def show(args: NoArgs, ctx: Ctx, settings: Settings) -> dict[str, int]:
        return {"retries": settings.retries}

    return app


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    probe_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env or {}, isatty=False)
    return out.getvalue(), err.getvalue()


def ndjson_error(argv: list[str], env: dict[str, str] | None = None) -> Any:
    out, err = run([*argv, "--format", "ndjson"], env)
    assert out == ""
    return json.loads(err)["error"]


def test_a_post_init_item_context_is_masked_on_the_ndjson_line() -> None:
    error = ndjson_error(["refused"])
    expected = {"password": MASKED, "n": {"token": MASKED}, "plain": "ok"}
    assert error["context"] == expected
    assert error["errors"] == [{"context": expected, "message": "Bad."}]
    assert WORD not in json.dumps(error)


def test_each_collected_item_is_masked_and_one_without_a_context_is_kept() -> None:
    error = ndjson_error(["collected"])
    assert error["errors"] == [
        {"context": {"api_key": MASKED}, "message": "First."},
        {"message": "Second."},
    ]


def test_a_scalar_parse_item_context_is_masked_on_the_ndjson_line() -> None:
    error = ndjson_error(["two", "--first", WORD, "--second", WORD])
    contexts = [item["context"] for item in error["errors"]]
    assert contexts == [{"secret": MASKED, "flag": "first"}, {"secret": MASKED, "flag": "second"}]
    assert WORD not in json.dumps(error)


def test_the_stdout_envelope_keeps_the_item_context() -> None:
    out, _ = run(["refused", "--format", "json"])
    [item] = json.loads(out)["error"]["errors"]
    assert item["context"] == {"password": WORD, "n": {"token": WORD}, "plain": "ok"}


def test_the_plain_lines_still_print_no_item_context() -> None:
    _, err = run(["collected", "--format", "plain"])
    assert WORD not in err
    assert "api_key" not in err


def test_treaty_s_own_name_field_in_an_item_is_still_written() -> None:
    # CONFIG_INVALID's "key" holds the setting's name, not a credential (NAME_CONTEXT)
    error = ndjson_error(["show"], {"PROBE_RETRIES": "many"})
    assert error["code"] == "CONFIG_INVALID"
    expected = {"key": "retries", "source": "PROBE_RETRIES"}
    assert error["context"] == expected
    assert [item["context"] for item in error["errors"]] == [expected]


class Disguised(str):
    """A key whose text names a secret, though its ``__str__`` does not"""

    __slots__ = ()

    def __str__(self) -> str:
        return "x"


def disguised_context() -> dict[object, object]:
    return {Disguised("password"): WORD, "n": {Disguised("token"): WORD}, "plain": "ok"}


@dataclass(frozen=True, slots=True)
class DisguisedCollected:
    def __post_init__(self) -> None:
        raise ParseError.combine(
            [ParseError("first", context=disguised_context()), ParseError("second")]
        )


@dataclass(frozen=True, slots=True)
class DisguisedRefused:
    def __post_init__(self) -> None:
        raise ParseError("bad", context=disguised_context())


@dataclass(frozen=True, slots=True)
class Hidden:
    value: str


def parse_hidden(text: str) -> Hidden:
    raise ParseError("refused", context={Disguised("secret"): text})


@dataclass(frozen=True, slots=True)
class TwoHidden:
    first: Hidden = Flag(description="A value")
    second: Hidden = Flag(description="Another value")


def disguised_app() -> App:
    app = App("probe", version="1.0.0")
    app.scalar(Hidden, parse=parse_hidden)

    @app.command("collected", description="Collected", danger_level="safe", exit_codes=())
    def collected(args: DisguisedCollected, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("refused", description="Refused", danger_level="safe", exit_codes=())
    def refused(args: DisguisedRefused, ctx: Ctx) -> dict[str, bool]:
        return {}

    @app.command("two", description="Two", danger_level="safe", exit_codes=())
    def two(args: TwoHidden, ctx: Ctx) -> dict[str, bool]:
        return {}

    return app


def disguised_err(argv: list[str]) -> str:
    err = io.StringIO()
    disguised_app().run(
        argv, stdin=io.StringIO(), stdout=io.StringIO(), stderr=err, env={}, isatty=False
    )
    return err.getvalue()


def test_an_args_item_context_key_is_judged_by_both_texts_on_stderr() -> None:
    # An args __post_init__'s collected items are judged by both texts of each key, as
    # its top-level context is (#742)
    masked = {"x": MASKED, "n": {"x": MASKED}, "plain": "ok"}
    for command in ("collected", "refused"):
        for fmt in ("plain", "ndjson"):
            assert WORD not in disguised_err([command, "--format", fmt]), (command, fmt)
        error = json.loads(disguised_err([command, "--format", "ndjson"]))["error"]
        assert error["errors"][0]["context"] == masked, command


def test_a_scalar_parse_item_context_key_is_judged_by_both_texts_on_stderr() -> None:
    argv = ["two", "--first", WORD, "--second", WORD]
    for fmt in ("plain", "ndjson"):
        assert WORD not in disguised_err([*argv, "--format", fmt]), fmt
    error = json.loads(disguised_err([*argv, "--format", "ndjson"]))["error"]
    contexts = [item["context"] for item in error["errors"]]
    assert contexts == [{"x": MASKED, "flag": "first"}, {"x": MASKED, "flag": "second"}]
