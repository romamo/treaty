"""A phase 1 ``ParseError`` from user code whose suggestion is not text, such as
``ParseError("refused", suggestion=123)`` from an args ``__post_init__``, a scalar's
``parse=``, or an ``exec_fallback``, is refused with one ``INVALID_EXIT`` envelope, not a
crash of treaty (#620). A text suggestion is redacted as before (#165)."""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Flag, ParseError

SECRET = "Zq7-supersecret-value-91"


@dataclass(frozen=True, slots=True)
class Code:
    value: str


def parse_code(text: str) -> Code:
    if text == "number":
        raise ParseError("refused", suggestion=123)  # type: ignore[arg-type]
    return Code(text)


@dataclass(frozen=True, slots=True)
class PostArgs:
    password: str = Flag(description="Password", secret=True)
    mode: str = Flag(default="number", description="How the check fails")

    def __post_init__(self) -> None:
        if self.mode == "number":
            raise ParseError("refused", suggestion=123)  # type: ignore[arg-type]
        raise ParseError("refused", suggestion=f"not {self.password}")


@dataclass(frozen=True, slots=True)
class ScalarArgs:
    code: Code = Flag(description="A code")


def fallback(cmd: str, payload: Mapping[str, object]) -> object:
    if "password" in payload:
        raise ParseError("refused", suggestion=f"not {payload['password']}")
    raise ParseError("refused", suggestion=123)  # type: ignore[arg-type]


def probe_app() -> App:
    app = App("probe", version="1.0.0", exec_fallback=fallback)
    app.scalar(Code, parse=parse_code)

    @app.command("post", description="Post", danger_level="safe", exit_codes=())
    def post(args: PostArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command("scalar", description="Scalar", danger_level="safe", exit_codes=())
    def scalar(args: ScalarArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    return app


def run(argv: list[str], stdin: str = "") -> tuple[int, list[str], str]:
    out, err = io.StringIO(), io.StringIO()
    code = probe_app().run(
        argv, stdin=io.StringIO(stdin), stdout=out, stderr=err, env={"PW": SECRET}, isatty=False
    )
    return code, out.getvalue().splitlines(), err.getvalue()


@pytest.mark.parametrize(
    ("argv", "stdin", "command"),
    [
        (["post", "--password-from-env", "PW"], "", "post"),
        (["scalar", "--code", "number"], "", "scalar"),
        (["exec"], json.dumps({"_cmd": "old"}) + "\n", "old"),
    ],
)
def test_a_phase1_error_whose_suggestion_is_not_text_is_invalid_exit(
    argv: list[str], stdin: str, command: str
) -> None:
    code, lines, err = run([*argv, "--format", "json"], stdin)
    assert len(lines) == 1 and "Traceback" not in err
    envelope = json.loads(lines[0])
    error = envelope["error"]
    assert code == 1 and envelope["meta"]["exit_code"] == 1
    assert error["code"] == "INVALID_EXIT" and error["phase"] == "validation"
    message = str(error["message"])
    assert f"Command {command} " in message and "ParseError" in message
    assert "suggestion is not text but int" in message and "suggestions are text" in message
    assert error["context"] == {"command": command}


def test_a_text_suggestion_from_post_init_is_still_redacted() -> None:
    code, lines, err = run(["post", "--password-from-env", "PW", "--mode", "text"])
    assert code == 2 and SECRET not in "".join(lines) + err
    error = json.loads(lines[0])["error"]
    assert error["code"] == "ARG_ERROR" and error["suggestion"] == "not [REDACTED]"


def test_a_text_suggestion_from_exec_fallback_is_redacted() -> None:
    line = json.dumps({"_cmd": "old", "password": SECRET})
    _, lines, err = run(["exec"], line + "\n")
    assert SECRET not in "".join(lines) + err
    error = json.loads(lines[0])["error"]
    assert error["code"] == "ARG_ERROR" and error["suggestion"] == "not [REDACTED]"
