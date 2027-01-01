"""An object whose ``__str__`` raises in an ``exec_fallback`` refusal's context, as a
value or as a mapping key, is written as ``[UNPRINTABLE]`` (#585): the envelope is still
written, naming the error, with no partial text of the object."""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import pytest

from treaty import App, Ctx, Exit, FrameworkCode, NoArgs, ParseError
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


class Unreadable:
    """An object every attribute read of raises, ``__class__`` included"""

    def __getattribute__(self, name: str) -> object:
        raise RuntimeError("boom")


def unreadable_exit_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context={"v": Unreadable(), "ok": 1})

    return app


def test_a_declared_exit_with_an_unreadable_context_value_keeps_its_code() -> None:
    # Reading the value's type runs its __getattribute__, user code (#651)
    out, err = io.StringIO(), io.StringIO()
    code = unreadable_exit_app().run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False
    )
    envelope = json.loads(out.getvalue())
    assert code == FrameworkCode.NOT_FOUND
    assert envelope["error"]["code"] == "NOT_FOUND"
    assert envelope["error"]["context"] == {"v": "[UNPRINTABLE]", "ok": 1}
    assert "Traceback" not in err.getvalue()


def test_a_declared_exit_with_an_unreadable_context_value_in_plain_format() -> None:
    err = io.StringIO()
    code = unreadable_exit_app().run(
        ["get", "--format", "plain"],
        stdin=io.StringIO(),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == FrameworkCode.NOT_FOUND
    assert "probe: NOT_FOUND: Missing.\n" in err.getvalue()
    assert "  v: [UNPRINTABLE]\n" in err.getvalue()
    assert "Traceback" not in err.getvalue()


def test_a_declared_exit_with_an_unreadable_nested_context_key_is_invalid_exit() -> None:
    # A key is not text unless its type says so, and reading that runs its __getattribute__
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context={"v": {Unreadable(): 1}})

    out, err = io.StringIO(), io.StringIO()
    app.run(["get"], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    assert json.loads(out.getvalue())["error"]["code"] == "INVALID_EXIT"
    assert "Traceback" not in err.getvalue()


def test_unreadable_output_data_still_fails() -> None:
    # The placeholder is for an error's context only: data has no such stand-in
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"v": Unreadable()}

    out = io.StringIO()
    code = app.run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    assert code != 0
    assert "[UNPRINTABLE]" not in out.getvalue()


class Spooked(type):
    """A metaclass whose attribute lookup raises: the dataclass check reads the class"""

    def __getattribute__(cls, name: str) -> object:
        raise RuntimeError("spooked")


class Ghost(metaclass=Spooked):
    pass


def test_output_data_whose_type_cant_be_read_is_refused_not_a_crash() -> None:
    # Its class's lookup is user code (#709): the value is refused as one the serializer
    # can't write, never a HANDLER_CRASHED
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"v": Ghost()}

    out = io.StringIO()
    code = app.run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    error = json.loads(out.getvalue())["error"]
    assert code != 0
    assert error["code"] != "HANDLER_CRASHED"
    assert "attribute lookup raises" in error["message"]


def test_a_declared_exit_with_a_context_value_whose_type_cant_be_read() -> None:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context={"v": Ghost(), "ok": 1})

    out = io.StringIO()
    code = app.run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    assert code == FrameworkCode.NOT_FOUND
    assert json.loads(out.getvalue())["error"]["context"] == {"v": "[UNPRINTABLE]", "ok": 1}


@dataclass
class UnreadField:
    """A dataclass whose field read raises: the read is user code (#805)"""

    p: int

    def __getattribute__(self, name: str) -> object:
        if name == "p":
            raise RuntimeError("no p")
        return object.__getattribute__(self, name)


def unread_field_exit_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("gone", context={"u": UnreadField(1), "ok": 1})

    return app


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_a_declared_exit_with_a_dataclass_whose_field_read_raises(fmt: str) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = unread_field_exit_app().run(
        ["get", "--format", fmt], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False
    )
    # ndjson writes the error as one JSON line on stderr
    [line] = (out if fmt == "json" else err).getvalue().splitlines()
    envelope = json.loads(line)
    assert code == FrameworkCode.NOT_FOUND
    assert envelope["error"]["code"] == "NOT_FOUND"
    assert envelope["error"]["context"] == {"u": "[UNPRINTABLE]", "ok": 1}
    assert "Traceback" not in err.getvalue()


def test_output_data_holding_a_dataclass_whose_field_read_raises_is_refused() -> None:
    # Data has no placeholder: refused naming the field, as an unreadable class is (#709)
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"v": UnreadField(1)}

    out = io.StringIO()
    code = app.run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    error = json.loads(out.getvalue())["error"]
    assert code != 0
    assert error["code"] == "INVALID_OUTPUT"
    assert "field 'p'" in error["message"]
    assert "[UNPRINTABLE]" not in out.getvalue()


def test_an_interrupt_from_str_still_propagates() -> None:
    with pytest.raises(KeyboardInterrupt):
        json_safe(Interrupting())
