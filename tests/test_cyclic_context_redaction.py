"""A container that holds itself in an error's context is redacted with the cycle cut
(#580): the envelope is still written, naming the error, with no secret in it."""

import io
import json
from collections import namedtuple
from collections.abc import Mapping
from dataclasses import dataclass

from treaty import App, Ctx, Exit, Flag, ParseError
from treaty._redact import redacted, scrub, scrub_fields

WORD = "sk_live_abcdef"
Pair = namedtuple("Pair", "token rest")


def redact(text: str) -> str:
    return text.replace(WORD, "[REDACTED]")


class ListLoop:
    """An exec_fallback refusing with a list that holds itself"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        loop: list[object] = [payload["password"]]
        loop.append(loop)
        raise ParseError("bad", context={"loop": loop})


class TupleLoop:
    """An exec_fallback refusing with a tuple whose list holds the tuple"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        inner: list[object] = [payload["password"]]
        pair = (inner,)
        inner.append(pair)
        raise ParseError("bad", context={"pair": pair})


class NamedLoop:
    """An exec_fallback refusing with a namedtuple whose list holds the namedtuple"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        inner: list[object] = []
        pair = Pair(payload["password"], inner)
        inner.append(pair)
        raise ParseError("bad", context={"pair": pair})


def fallback_out(fallback: object) -> str:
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


def test_a_self_holding_list_in_an_exec_fallback_context_is_cut_and_redacted() -> None:
    out = fallback_out(ListLoop())
    assert WORD not in out
    error = json.loads(out)["error"]
    assert error["code"] == "ARG_ERROR"
    assert error["context"] == {"loop": ["[REDACTED]", "[CYCLE]"]}


def test_a_tuple_cycle_in_an_exec_fallback_context_is_cut_and_redacted() -> None:
    out = fallback_out(TupleLoop())
    assert WORD not in out
    assert json.loads(out)["error"]["context"] == {"pair": [["[REDACTED]", "[CYCLE]"]]}


def test_a_namedtuple_cycle_in_an_exec_fallback_context_is_cut_and_redacted() -> None:
    out = fallback_out(NamedLoop())
    assert WORD not in out
    assert json.loads(out)["error"]["context"] == {"pair": ["[REDACTED]", ["[CYCLE]"]]}


def test_the_walks_cut_a_cycle_and_redact_a_shared_value_twice() -> None:
    loop: list[object] = [WORD]
    loop.append(loop)
    looped: dict[str, object] = {"note": WORD}
    looped["self"] = looped
    shared = [WORD]
    for walk in (lambda v: scrub("", v, redact), lambda v: redacted(v, redact)):
        assert walk({"loop": loop}) == {"loop": ["[REDACTED]", "[CYCLE]"]}
        assert walk(looped) == {"note": "[REDACTED]", "self": "[CYCLE]"}
        # One list under two keys is no cycle: both are redacted
        assert walk({"a": shared, "b": shared}) == {"a": ["[REDACTED]"], "b": ["[REDACTED]"]}
        inner: list[object] = []
        pair = Pair(WORD, inner)
        inner.append(pair)
        shown = walk(pair)
        assert type(shown) is Pair and shown == Pair("[REDACTED]", ["[CYCLE]"])
    assert scrub_fields(looped, redact) == {"note": "[REDACTED]", "self": "[CYCLE]"}


@dataclass(frozen=True, slots=True)
class WordArgs:
    word: str = Flag(default="", secret=True, description="A string secret")


def test_a_self_holding_list_in_a_handler_arg_error_is_still_written() -> None:
    # json_safe, which runs before redacted on this path, stops at its depth limit
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: WordArgs, ctx: Ctx) -> dict[str, bool]:
        loop: list[object] = [args.word]
        loop.append(loop)
        raise Exit.ARG_ERROR("bad", context={"loop": loop})

    out = io.StringIO()
    app.run(
        ["fail", "--word-from-env", "PROBE_WORD"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=io.StringIO(),
        env={"PROBE_WORD": WORD},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    error = json.loads(out.getvalue())["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    assert "[REDACTED]" in json.dumps(error["context"])
