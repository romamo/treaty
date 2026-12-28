"""An object in an ``exec_fallback`` refusal's context, such as a dataclass, is written as
its text with the run's secret values redacted (#579), for a ``ParseError`` and an
``InputRequired`` alike."""

import io
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from treaty import App, ParseError
from treaty._prompt import InputRequired

WORD = "sk_live_abcdef"


@dataclass
class Box:
    value: object


class BoxedParseError:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        context = {"box": Box(payload["password"]), "auth_token": Box("plain")}
        raise ParseError("bad", context=context)


class BoxedInputRequired:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        context = {"box": Box(payload["password"])}
        raise InputRequired("NEEDS_ANSWER", "need", suggestion="pass --yes", context=context)


def fallback_out(fallback: Callable[[str, Mapping[str, object]], object]) -> str:
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=fallback).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    return out.getvalue()


def test_a_dataclass_in_a_parse_error_context_is_redacted() -> None:
    out = fallback_out(BoxedParseError())
    assert WORD not in out
    error = json.loads(out)["error"]
    for context in (error["context"], error["errors"][0]["context"]):
        # The quoted spelling is replaced whole
        assert context["box"] == "Box(value=[REDACTED])"
        assert context["auth_token"] == "[REDACTED]"  # a secret-named key hides it whole


def test_a_dataclass_in_an_input_required_context_is_redacted() -> None:
    out = fallback_out(BoxedInputRequired())
    assert WORD not in out
    envelope = json.loads(out)
    assert envelope["error"]["code"] == "NEEDS_ANSWER"
    assert envelope["error"]["context"]["box"] == "Box(value=[REDACTED])"
