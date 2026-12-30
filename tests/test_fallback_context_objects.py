"""An object in an ``exec_fallback`` refusal's context, such as a dataclass, is written as
its text with the run's secret values redacted (#579), for a ``ParseError`` and an
``InputRequired`` alike."""

import io
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

from treaty import App, External, ParseError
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


@dataclass(frozen=True)
class Key:
    value: object


EXTERNAL_CONTEXTS: dict[str, dict] = {
    "value": {"v": External("secret")},
    "list": {"v": [External("secret")]},
    "key": {External("secret"): 1},
    "dataclass_key": {Key(External("secret")): 1},
}


class RaisesExternal:
    def __init__(self, how: str, raised: str) -> None:
        self.how, self.raised = how, raised

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        context = EXTERNAL_CONTEXTS[self.how]
        if self.raised == "input":
            raise InputRequired("NEEDS_ANSWER", "need", suggestion="pass --yes", context=context)
        raise ParseError("bad", context=context)


def test_external_in_an_exec_fallback_refusal_is_invalid_exit_never_its_repr() -> None:
    # #638: a ParseError or InputRequired from exec_fallback wrote an External in its
    # context as "External(value='secret')"
    for raised in ("parse", "input"):
        for how in EXTERNAL_CONTEXTS:
            out = fallback_out(RaisesExternal(how, raised))
            assert "External(" not in out and "secret" not in out, (raised, how)
            error = json.loads(out)["error"]
            assert error["code"] == "INVALID_EXIT", (raised, how)
            assert "treaty.External" in error["message"]


class Sealed(tuple[object, ...]):
    """A tuple subclass whose ``__iter__`` raises: the scrub writes it ``[REDACTED]`` (#578)"""

    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


SEALED_CONTEXTS: dict[str, dict] = {
    "sibling": {"a": Sealed((1,)), "b": External("secret")},
    "list": {"a": [Sealed((1,)), External("secret")]},
}


class RaisesSealed:
    def __init__(self, how: str, raised: str) -> None:
        self.how, self.raised = how, raised

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        context = SEALED_CONTEXTS[self.how]
        if self.raised == "input":
            raise InputRequired("NEEDS_ANSWER", "need", suggestion="pass --yes", context=context)
        raise ParseError("bad", context=context)


def test_an_external_past_a_value_whose_iter_raises_is_still_refused() -> None:
    # A value the scrub writes [REDACTED] whole holds no External, and the walk goes on
    # past it to the External beside it
    for raised in ("parse", "input"):
        for how in SEALED_CONTEXTS:
            out = fallback_out(RaisesSealed(how, raised))
            assert "External(" not in out and "secret" not in out, (raised, how)
            assert json.loads(out)["error"]["code"] == "INVALID_EXIT", (raised, how)
