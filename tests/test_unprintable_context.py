"""An object whose ``__str__`` raises in an ``exec_fallback`` refusal's context, as a
value or as a mapping key, is written as ``[UNPRINTABLE]`` (#585): the envelope is still
written, naming the error, with no partial text of the object."""

import io
import json
from collections.abc import Mapping
from typing import Any

import pytest

from treaty import App, Ctx, NoArgs, ParseError
from treaty._envelope import json_safe
from treaty._redact import redacted, scrub_fields


class Unprintable:
    """An object whose text is user code that raises"""

    def __str__(self) -> str:
        raise ValueError("no text")


class Interrupting:
    def __str__(self) -> str:
        raise KeyboardInterrupt


class Printable:
    def __str__(self) -> str:
        return "printable"


class AsValue:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"thing": Unprintable(), "ok": Printable()})


class AsKeys:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"table": {Unprintable(): 1, Unprintable(): 2}})


def fallback_run(fallback: object) -> tuple[int, Any]:
    out = io.StringIO()
    line = {"_cmd": "old", "password": "sk_live_abcdef"}
    code = App("bean", version="1.0.0", exec_fallback=fallback).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    return code, json.loads(out.getvalue())


def test_an_unprintable_context_value_is_written_as_a_placeholder() -> None:
    code, envelope = fallback_run(AsValue())
    assert code == 1  # exec's own exit code when a line failed
    assert envelope["meta"]["exit_code"] == 2
    error = envelope["error"]
    assert error["code"] == "ARG_ERROR"
    assert error["context"] == {"thing": "[UNPRINTABLE]", "ok": "printable"}


def test_two_unprintable_context_keys_are_both_kept() -> None:
    code, envelope = fallback_run(AsKeys())
    assert code == 1
    assert envelope["meta"]["exit_code"] == 2
    table = envelope["error"]["context"]["table"]
    assert table == {"[UNPRINTABLE]": 1, "[UNPRINTABLE]#2": 2}


def test_json_safe_and_the_walks_write_the_placeholder() -> None:
    assert json_safe({"v": Unprintable(), "p": Printable()}) == {
        "v": "[UNPRINTABLE]",
        "p": "printable",
    }
    assert json_safe({Unprintable(): 1, Unprintable(): 2}) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
    assert redacted({Unprintable(): 1, Unprintable(): 2}, str) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
    assert scrub_fields({Unprintable(): 1}) == {"[UNPRINTABLE]": 1}


def test_a_real_key_spelled_as_a_suffixed_placeholder_drops_no_entry() -> None:
    # The second placeholder took "[UNPRINTABLE]#2"; the real key after it is suffixed
    table = {Unprintable(): 1, Unprintable(): 2, "[UNPRINTABLE]#2": 3}
    assert json_safe(table) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
        "[UNPRINTABLE]#2#2": 3,
    }


def test_an_unprintable_context_value_on_a_terminal_stderr_line_is_a_placeholder() -> None:
    # A handler's ParseError keeps its raw context; the stderr lines print it
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise ParseError("bad", context={"thing": Unprintable(), "rows": [{"k": Unprintable()}]})

    err = io.StringIO()
    code = app.run(
        ["fail"], stdin=io.StringIO(), stdout=io.StringIO(), stderr=err, env={}, isatty=True
    )
    assert code == 1
    assert "  thing: [UNPRINTABLE]\n" in err.getvalue()
    assert '  rows: {"k": "[UNPRINTABLE]"}\n' in err.getvalue()


class InASet:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"s": {Unprintable(), "sk_live_abcdef"}})


def test_an_unprintable_item_of_a_redacted_set_is_a_placeholder() -> None:
    # A set with a secret becomes a list sorted by its items' text (#592)
    code, envelope = fallback_run(InASet())
    assert code == 1
    assert envelope["meta"]["exit_code"] == 2
    assert sorted(envelope["error"]["context"]["s"]) == ["[REDACTED]", "[UNPRINTABLE]"]


def test_an_interrupt_from_str_still_propagates() -> None:
    with pytest.raises(KeyboardInterrupt):
        json_safe(Interrupting())
