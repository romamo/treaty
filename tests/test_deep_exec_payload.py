"""An exec line whose payload nests a list 5,000 deep still writes its envelope (#588):
the search for secret values stops at the envelope's depth limit, and a secret within
it is still learned and redacted."""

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
