"""A dataclass in a context reaches ``App.call`` and MCP callers as plain ``str`` text:
the form the stderr lines mask (#745) is private, outside the envelope and equality."""

from dataclasses import dataclass

from treaty import App, Ctx, Envelope, NoArgs, ParseError
from treaty._envelope import ErrorDetail, WarningDetail
from treaty._mcp import call_tool, tool_entries


@dataclass
class Box:
    name: str
    password: str


SHOWN = "Box(name='b', password='hunter2')"
CONTEXT = {"box": SHOWN, "items": [{"box": SHOWN}]}


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        ctx.warn("CODE", "w", box=Box("b", "hunter2"), items=[{"box": Box("b", "hunter2")}])
        return {"n": 1}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=())
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        context = {"box": Box("b", "hunter2"), "items": [{"box": Box("b", "hunter2")}]}
        raise ParseError("bad", context=context)

    return app


def results(name: str) -> list[Envelope]:
    app = probe_app()
    tool = call_tool(app, {e.name: e for e in tool_entries(app)}, name, {}, env={})
    called = app.call(name, {}, env={})
    assert isinstance(tool, Envelope) and isinstance(called, Envelope)
    return [called, tool]


def plain(context: object) -> None:
    """Every text in ``context`` is a ``str``, never a subclass"""
    assert isinstance(context, dict)
    box = context["box"]
    assert type(box) is str
    [item] = context["items"]
    assert type(item["box"]) is str


def test_a_warning_context_holds_plain_str() -> None:
    for envelope in results("warn"):
        [warning] = envelope.warnings
        assert warning.context == CONTEXT
        plain(warning.context)
        assert warning == WarningDetail("CODE", "w", context=CONTEXT)
        assert warning.to_json() == {"code": "CODE", "message": "w", "context": CONTEXT}


def test_an_error_context_holds_plain_str() -> None:
    for envelope in results("fail"):
        error = envelope.error
        assert isinstance(error, ErrorDetail)
        assert error.context == CONTEXT
        plain(error.context)
        assert error.to_json()["context"] == CONTEXT
        assert "_logged" not in repr(error)
