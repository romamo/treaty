"""When several phase 1 errors are reported together, an item whose message or suggestion
is not text, such as ``suggestion=456`` from a scalar's ``parse=``, is refused with the
one ``INVALID_EXIT`` envelope a lone such error gets (#620), never written into an
``ARG_ERROR`` envelope's ``errors`` (#622)."""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Flag, ParseError


@dataclass(frozen=True, slots=True)
class Code:
    value: str


def parse_code(text: str) -> Code:
    if text == "number":
        raise ParseError("refused", suggestion=456)  # type: ignore[arg-type]
    if text == "message":
        raise ParseError(123)  # type: ignore[arg-type]
    if text == "bad":
        raise ParseError("refused", suggestion="pass a good code")
    return Code(text)


@dataclass(frozen=True, slots=True)
class TwoArgs:
    first: Code = Flag(description="A code")
    second: Code = Flag(description="Another code")


def probe_app() -> App:
    app = App("probe", version="1.0.0")
    app.scalar(Code, parse=parse_code)

    @app.command("two", description="Two", danger_level="safe", exit_codes=())
    def two(args: TwoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    return app


def run(argv: list[str]) -> tuple[int, list[str], str]:
    out, err = io.StringIO(), io.StringIO()
    code = probe_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue().splitlines(), err.getvalue()


@pytest.mark.parametrize(("second", "part"), [("number", "suggestion"), ("message", "message")])
def test_an_item_that_is_not_text_is_invalid_exit(second: str, part: str) -> None:
    code, lines, err = run(["two", "--first", "bad", "--second", second, "--format", "json"])
    assert len(lines) == 1 and "Traceback" not in err
    envelope = json.loads(lines[0])
    error = envelope["error"]
    assert code == 1 and envelope["meta"]["exit_code"] == 1
    assert error["code"] == "INVALID_EXIT" and error["phase"] == "validation"
    message = str(error["message"])
    assert "Command two " in message and "ParseError" in message
    assert f"{part} is not text but int" in message and f"{part}s are text" in message
    assert error["context"] == {"command": "two"}
    assert "errors" not in error


@pytest.mark.parametrize("second", ["number", "message"])
def test_an_item_that_is_not_text_is_invalid_exit_in_plain(second: str) -> None:
    code, lines, err = run(["two", "--first", "bad", "--second", second, "--format", "plain"])
    assert code == 1 and lines == []
    assert "INVALID_EXIT" in err and "Traceback" not in err


def test_text_items_still_go_out_as_arg_error() -> None:
    code, lines, _ = run(["two", "--first", "bad", "--second", "bad"])
    assert code == 2
    error = json.loads(lines[0])["error"]
    assert error["code"] == "ARG_ERROR"
    assert [item["suggestion"] for item in error["errors"]] == ["pass a good code"] * 2
