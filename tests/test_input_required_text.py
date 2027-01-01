"""An ``InputRequired`` whose message, or suggestion when given, is not text is refused with
``INVALID_EXIT``, from a handler and from an ``exec_fallback`` alike, as a phase 1
``ParseError`` is (#680)."""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pytest

from treaty import App, Ctx, Flag
from treaty._prompt import InputRequired

CASES = {
    "message": ({"message": 123, "suggestion": "pass --yes"}, "int"),
    "suggestion": ({"message": "need", "suggestion": ["pass --yes"]}, "list"),
}


def raise_input(part: str) -> None:
    fields: dict[str, Any] = {"message": "need an answer", "suggestion": "pass --yes"}
    if part in CASES:
        fields = dict(CASES[part][0])
    raise InputRequired(
        "NEEDS_ANSWER", fields["message"], suggestion=fields["suggestion"], context={}
    )


@dataclass(frozen=True, slots=True)
class PartArgs:
    part: str = Flag(default="none", description="The field that is not text")


def handler_run(part: str, *formats: str) -> tuple[int, str, str]:
    app = App("probe", version="1.0.0")

    @app.command("input", description="Input", danger_level="safe", exit_codes=())
    def input_(args: PartArgs, ctx: Ctx) -> dict[str, bool]:
        raise_input(args.part)
        return {}

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["input", "--part", part, *formats],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


def fallback_run(part: str, *formats: str) -> tuple[int, str, str]:
    def fallback(cmd: str, payload: Mapping[str, object]) -> object:
        raise_input(part)
        return {}

    out, err = io.StringIO(), io.StringIO()
    code = App("bean", version="1.0.0", exec_fallback=fallback).run(
        ["exec", *formats],
        stdin=io.StringIO(json.dumps({"_cmd": "old"}) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


RUNS = {"handler": handler_run, "fallback": fallback_run}


@pytest.mark.parametrize("path", list(RUNS))
@pytest.mark.parametrize("part", list(CASES))
def test_an_untext_input_required_is_refused_in_json(path: str, part: str) -> None:
    code, out, err = RUNS[path](part)
    envelope = json.loads(out.splitlines()[-1])
    error = envelope["error"]
    assert error["code"] == "INVALID_EXIT"
    assert f"{part} is not text but {CASES[part][1]}" in error["message"]
    assert "Traceback" not in err
    assert code == envelope["meta"]["exit_code"] == 1


@pytest.mark.parametrize("path", list(RUNS))
@pytest.mark.parametrize("part", list(CASES))
def test_an_untext_input_required_is_refused_in_plain(path: str, part: str) -> None:
    # exec writes an envelope line whatever the format; the handler's plain error is stderr
    code, out, err = RUNS[path](part, "--format", "plain")
    assert "INVALID_EXIT" in out + err
    assert "Traceback" not in err
    assert code == 1


@pytest.mark.parametrize("path", list(RUNS))
def test_a_text_input_required_is_unchanged_in_json(path: str) -> None:
    _, out, err = RUNS[path]("none")
    envelope = json.loads(out.splitlines()[-1])
    error = envelope["error"]
    assert envelope["meta"]["exit_code"] == 4
    assert error["code"] == "NEEDS_ANSWER"
    assert error["message"] == "Need an answer."
    assert error["suggestion"] == error["fix_required"] == "pass --yes"


def test_a_text_input_required_is_unchanged_in_plain() -> None:
    code, out, err = handler_run("none", "--format", "plain")
    assert code == 4
    assert "NEEDS_ANSWER" in err and "INVALID_EXIT" not in out + err
