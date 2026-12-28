"""An exec line whose payload nests a list 5,000 deep still writes its envelope (#588),
and the search for secret values still learns a secret at any depth."""

import io
import json
from collections.abc import Mapping

from treaty import App

WORD = "sk_live_abcdef"
DEPTH = 5000


class Echo:
    """An exec_fallback that keeps its payload and echoes the token it was sent"""

    def __init__(self) -> None:
        self.payloads: list[Mapping[str, object]] = []

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        self.payloads.append(payload)
        outer = payload["outer"]
        assert isinstance(outer, Mapping)
        inner = outer["a"]
        assert isinstance(inner, Mapping)
        return {"ok": True, "echo": inner["token"]}


def nesting(value: object) -> int:
    depth = 0
    while isinstance(value, list) and value:
        value = value[0]
        depth += 1
    return depth + 1 if isinstance(value, list) else depth


def test_a_5000_deep_exec_payload_writes_its_envelope_with_the_secret_redacted() -> None:
    line = (
        '{"_cmd": "old", "outer": {"a": {"token": "'
        + WORD
        + '"}}, "deep": '
        + "[" * DEPTH
        + "]" * DEPTH
        + "}\n"
    )
    echo = Echo()
    out = io.StringIO()
    try:
        code = App("bean", version="1.0.0", exec_fallback=echo).run(
            ["exec"],
            stdin=io.StringIO(line),
            stdout=out,
            stderr=io.StringIO(),
            env={},
            isatty=False,
        )
    except RecursionError:
        raise AssertionError("RecursionError escaped App.run") from None
    assert code == 0
    assert WORD not in out.getvalue()
    envelope = json.loads(out.getvalue().strip().splitlines()[-1])
    assert envelope["ok"] is True
    assert envelope["data"]["echo"] == "[REDACTED]"
    # The fallback gets the payload as sent, nesting and all
    (payload,) = echo.payloads
    assert nesting(payload["deep"]) == DEPTH


def dig(value: object) -> object:
    while isinstance(value, list):
        value = value[0]
    assert isinstance(value, Mapping)
    return value["token"]


def test_a_secret_past_the_depth_limit_is_still_redacted() -> None:
    """A command's data and an error's message are never cut, so a token deeper than 32
    that the fallback echoes there must be learned too"""
    deep: object = {"token": WORD}
    for _ in range(40):
        deep = [deep]
    out = io.StringIO()
    App("bean", version="1.0.0", exec_fallback=lambda cmd, p: {"echo": dig(p["deep"])}).run(
        ["exec"],
        stdin=io.StringIO(json.dumps({"_cmd": "old", "deep": deep}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    assert json.loads(out.getvalue())["data"] == {"echo": "[REDACTED]"}


def test_a_fallback_result_past_the_context_budget_is_written_in_full() -> None:
    """The budget that cuts an error context (#598) never reaches a command's data"""

    def fallback(cmd: str, payload: Mapping[str, object]) -> object:
        return [*range(20_000), {"echo": payload["token"]}]

    out = io.StringIO()
    code = App("bean", version="1.0.0", exec_fallback=fallback).run(
        ["exec"],
        stdin=io.StringIO(json.dumps({"_cmd": "old", "token": WORD}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert code == 0
    assert WORD not in out.getvalue()
    data = json.loads(out.getvalue())["data"]
    assert data == [*range(20_000), {"echo": "[REDACTED]"}]
