"""An ``exec_fallback`` that raises a ``ParseError`` collecting several errors gets every
one back in the envelope's ``errors``, each redacted as the top-level error is (#678):
its message and suggestion of the line's secret values, its context scrubbed. A
``treaty.External`` in an item's context is refused before the scrub (#640), and an item
whose suggestion is not text reaches the check that refuses it (#622)."""

import io
import json
from collections.abc import Mapping
from typing import Any

import pytest

from treaty import App, External, ParseError

SECRET = "sk_live_Zq7supersecret91"


def fallback(cmd: str, payload: Mapping[str, object]) -> object:
    token = payload["token"]
    match payload["mode"]:
        case "two":
            first = ParseError(
                f"token {token} is revoked",
                context={"field": "token", "seen": token},
                suggestion=f"stop sending {token}",
            )
            second = ParseError("limit must be at least 1", context={"field": "limit"})
            raise ParseError.combine([first, second])
        case "external":
            items = [ParseError("a"), ParseError("b", context={"v": External("secret")})]
            raise ParseError.combine(items)
        case "untext":
            items = [ParseError("a"), ParseError("b", suggestion=456)]  # type: ignore[arg-type]
            raise ParseError.combine(items)
    raise AssertionError(payload)


def run(mode: str) -> tuple[int, dict[str, Any], str]:
    """The line's exit code, its envelope, and stderr"""
    out, err = io.StringIO(), io.StringIO()
    line = {"_cmd": "old", "token": SECRET, "mode": mode}
    App("bean", version="1.0.0", exec_fallback=fallback).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert SECRET not in out.getvalue() + err.getvalue()
    assert "Traceback" not in err.getvalue()
    envelope = json.loads(out.getvalue())
    return envelope["meta"]["exit_code"], envelope, err.getvalue()


def test_every_collected_error_comes_back_redacted() -> None:
    code, envelope, _ = run("two")
    assert code == 2
    error = envelope["error"]
    assert error["code"] == "ARG_ERROR"
    first, second = error["errors"]
    assert first["message"] == "Token [REDACTED] is revoked."
    assert first["suggestion"] == "stop sending [REDACTED]"
    assert first["field"] == "token" and first["context"]["seen"] == "[REDACTED]"
    assert second["message"] == "Limit must be at least 1"
    assert second["field"] == "limit" and second["context"] == {"field": "limit"}


@pytest.mark.parametrize(
    ("mode", "why"),
    [("external", "with treaty.External in its context"), ("untext", "suggestion is not text")],
)
def test_a_malformed_item_is_invalid_exit(mode: str, why: str) -> None:
    code, envelope, _ = run(mode)
    assert code == 1
    error = envelope["error"]
    assert error["code"] == "INVALID_EXIT"
    assert why in str(error["message"]) and "External(" not in json.dumps(envelope)
