"""A phase 1 ``ParseError`` from user code with malformed fields is refused with one
``INVALID_EXIT`` envelope, as one whose message or suggestion is not text is (#620,
#622): an ``errors`` entry that is not a ``ParseError``, a ``code`` that is not text,
at the top level or in an item, and an item carrying ``errors`` of its own, which the
envelope has no place for (#687). Well-formed errors, text codes included, still go out
as ``ARG_ERROR``."""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Flag, ParseError


@dataclass(frozen=True, slots=True)
class Code:
    value: str


def raised(mode: str) -> ParseError:
    """A fresh error each run, as the framework may annotate the one it catches"""
    match mode:
        case "entry":
            return ParseError("refused", errors=["x"])  # type: ignore[list-item]
        case "entries":
            return ParseError("refused", errors=["x", ParseError("y")])  # type: ignore[list-item]
        case "code":
            return ParseError("refused", code=5)  # type: ignore[arg-type]
        case "item_code":
            return ParseError("refused", errors=[ParseError("b", code=5), ParseError("c")])  # type: ignore[arg-type]
        case "nested":
            inner = ParseError("inner", errors=[ParseError("deep")])
            return ParseError("refused", errors=[inner, ParseError("d")])
        case "texts":
            items = [ParseError("b", code="FIRST"), ParseError("c", code="SECOND")]
            return ParseError("refused", errors=items)
        case "text_code":
            return ParseError("refused", code="MY_CODE")
    raise AssertionError(mode)


MODES = {"entry", "entries", "code", "item_code", "nested", "texts", "text_code"}


def parse_code(text: str) -> Code:
    if text in MODES:
        raise raised(text)
    if text == "bad":
        raise ParseError("refused", suggestion="pass a good code")
    return Code(text)


@dataclass(frozen=True, slots=True)
class PostArgs:
    mode: str = Flag(description="How the check fails")

    def __post_init__(self) -> None:
        raise raised(self.mode)


@dataclass(frozen=True, slots=True)
class TwoArgs:
    first: Code = Flag(description="A code")
    second: Code = Flag(description="Another code")


def fallback(cmd: str, payload: Mapping[str, object]) -> object:
    raise raised(str(payload["mode"]))


def probe_app() -> App:
    app = App("probe", version="1.0.0", exec_fallback=fallback)
    app.scalar(Code, parse=parse_code)

    @app.command("post", description="Post", danger_level="safe", exit_codes=())
    def post(args: PostArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command("two", description="Two", danger_level="safe", exit_codes=())
    def two(args: TwoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    return app


def run(argv: list[str], stdin: str = "") -> tuple[int, list[str], str]:
    out, err = io.StringIO(), io.StringIO()
    code = probe_app().run(
        argv, stdin=io.StringIO(stdin), stdout=out, stderr=err, env={}, isatty=False
    )
    return code, out.getvalue().splitlines(), err.getvalue()


ENTRY = "errors hold a str rather than a ParseError"
CODE = "code is not text but int; codes are text"
NESTED = "errors entry carries errors of its own"

REFUSED = [
    (["post", "--mode", "entry"], "", "post", ENTRY),
    (["post", "--mode", "entries"], "", "post", ENTRY),
    (["two", "--first", "bad", "--second", "entry"], "", "two", ENTRY),
    (["two", "--first", "entry", "--second", "entry"], "", "two", ENTRY),
    (["post", "--mode", "code"], "", "post", CODE),
    (["post", "--mode", "item_code"], "", "post", CODE),
    (["two", "--first", "bad", "--second", "code"], "", "two", CODE),
    (["exec"], json.dumps({"_cmd": "old", "mode": "code"}) + "\n", "old", CODE),
    (["post", "--mode", "nested"], "", "post", NESTED),
    (["two", "--first", "bad", "--second", "nested"], "", "two", NESTED),
]


@pytest.mark.parametrize(("argv", "stdin", "command", "why"), REFUSED)
def test_a_malformed_parse_error_is_invalid_exit(
    argv: list[str], stdin: str, command: str, why: str
) -> None:
    code, lines, err = run([*argv, "--format", "json"], stdin)
    assert len(lines) == 1 and "Traceback" not in err
    envelope = json.loads(lines[0])
    error = envelope["error"]
    assert code == 1 and envelope["meta"]["exit_code"] == 1
    assert error["code"] == "INVALID_EXIT" and error["phase"] == "validation"
    message = str(error["message"])
    assert f"Command {command} " in message and "ParseError" in message and why in message
    assert error["context"] == {"command": command}
    assert "errors" not in error


@pytest.mark.parametrize(("argv", "command", "why"), [(a, c, w) for a, s, c, w in REFUSED if not s])
def test_a_malformed_parse_error_is_invalid_exit_in_plain(
    argv: list[str], command: str, why: str
) -> None:
    code, lines, err = run([*argv, "--format", "plain"])
    assert code == 1 and lines == []
    assert "INVALID_EXIT" in err and why in err and "Traceback" not in err


@dataclass(frozen=True, slots=True)
class EnvArgs:
    code: Code = Flag(description="A code", env=("CODE_VAR",))


def from_variable(mode: str) -> tuple[int, list[str], str]:
    """A run whose ``Code`` is read from a variable holding ``mode`` (#824)"""
    app = probe_app()

    @app.command("env", description="Env", danger_level="safe", exit_codes=())
    def env(args: EnvArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["env", "--format", "json"],
        stdout=out,
        stderr=err,
        env={"CODE_VAR": mode},
        isatty=False,
    )
    return code, out.getvalue().splitlines(), err.getvalue()


@pytest.mark.parametrize(
    ("mode", "why"),
    [("entry", ENTRY), ("entries", ENTRY), ("item_code", CODE), ("nested", NESTED)],
)
def test_a_malformed_parse_error_from_a_variable_is_invalid_exit(mode: str, why: str) -> None:
    code, lines, err = from_variable(mode)
    error = json.loads(lines[0])["error"]
    assert code == 1 and error["code"] == "INVALID_EXIT" and "Traceback" not in err
    assert why in str(error["message"])


def test_the_errors_of_a_parse_error_from_a_variable_each_name_it() -> None:
    code, lines, _ = from_variable("texts")
    error = json.loads(lines[0])["error"]
    assert code == 2 and error["code"] == "ARG_ERROR"
    # The entries name no flag, so --code is also reported missing, as on argv
    named = [e for e in error["errors"] if "source" in e.get("context", {})]
    assert [(e["code"], e["message"], e["context"]["source"]) for e in named] == [
        ("FIRST", "CODE_VAR: b.", "CODE_VAR"),
        ("SECOND", "CODE_VAR: c.", "CODE_VAR"),
    ]


def test_text_codes_still_go_out_as_arg_error() -> None:
    code, lines, _ = run(["post", "--mode", "texts"])
    assert code == 2
    error = json.loads(lines[0])["error"]
    assert error["code"] == "ARG_ERROR"
    assert [item["code"] for item in error["errors"]] == ["FIRST", "SECOND"]
    code, lines, _ = run(["post", "--mode", "text_code"])
    assert code == 2 and json.loads(lines[0])["error"]["code"] == "MY_CODE"
