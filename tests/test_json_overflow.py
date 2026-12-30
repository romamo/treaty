"""A JSON number that overflows to infinity, such as ``1e999``, is refused as the
``Infinity`` word is, so no bare ``Infinity`` reaches the audit log (#669)"""

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from treaty import App, Ctx, McpServe, McpTool, NoArgs
from treaty._json5 import loads_forgiving, loads_strict

OVERFLOWS = pytest.mark.parametrize(
    "number", ["1e999", "-1e999", "1" + "0" * 400 + ".5"], ids=["big", "negative", "fixed"]
)


def strict_lines(path: Path) -> list[dict[str, object]]:
    """Each line of the log, read as strict JSON: NaN and Infinity refused"""

    def no_constant(name: str) -> object:
        raise AssertionError(f"{name} in the audit log")

    text = path.read_text(encoding="utf-8")
    return [json.loads(line, parse_constant=no_constant) for line in text.splitlines()]


@OVERFLOWS
def test_the_reader_refuses_a_number_that_overflows(number: str) -> None:
    for read in (loads_strict, loads_forgiving):
        with pytest.raises(ValueError, match="infinity"):
            read(f'{{"n": {number}}}')


def test_the_reader_keeps_a_large_finite_number() -> None:
    assert loads_strict('{"n": 1e308, "m": -1.5e308}') == {"n": 1e308, "m": -1.5e308}


class Legacy:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        return {"cmd": cmd}


def exec_lines(plan: str, log: Path) -> list[dict[str, object]]:
    app = App("bean", version="1.0.0", exec_fallback=Legacy())
    out = io.StringIO()
    app.run(
        ["exec", "--ignore-errors"],
        stdin=io.StringIO(plan),
        stdout=out,
        stderr=io.StringIO(),
        env={"BEAN_AUDIT_LOG": str(log)},
        isatty=False,
    )
    return [json.loads(line) for line in out.getvalue().splitlines()]


@OVERFLOWS
def test_an_exec_fallback_line_with_an_overflowing_number_is_refused(
    tmp_path: Path, number: str
) -> None:
    log = tmp_path / "audit.jsonl"
    plan = f'{{"_cmd": "old", "n": {number}}}\n{{"_cmd": "old", "n": 1}}\n'
    refused, ran = exec_lines(plan, log)
    assert refused["ok"] is False and ran["ok"] is True
    # The same answer as the Infinity word, which strict JSON already refuses
    [word, _] = exec_lines('{"_cmd": "old", "n": Infinity}\n{"_cmd": "old", "n": 1}\n', log)
    assert refused["error"]["code"] == word["error"]["code"]  # type: ignore[index]
    assert refused["error"]["context"]["line"] == 1  # type: ignore[index]
    assert all(entry["args"] == {"n": 1} for entry in strict_lines(log))


@dataclass(frozen=True, slots=True)
class Echoed:
    said: str


def echo(arguments: Mapping[str, object], ctx: Ctx) -> Echoed:
    return Echoed(str(arguments.get("n")))


def test_a_provided_tool_call_with_an_overflowing_number_is_refused(tmp_path: Path) -> None:
    from treaty._mcp_serve import provided_tools

    tool = McpTool(
        name="echo",
        description="Echo a number",
        input_schema={
            "type": "object",
            "properties": {"n": {"type": "number"}, "nested": {"type": "array"}},
        },
        handler=echo,
    )
    app = App("x", version="1.0.0", mcp=McpServe(args=NoArgs, tools=lambda args, ctx: [tool]))
    ctxs: list[Ctx] = []

    @app.command("grab", description="Grab the ctx", danger_level="safe", exit_codes=())
    def grab(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        ctxs.append(ctx)
        return {}

    app.call("grab", {})
    assert app.mcp is not None
    provided = provided_tools(app, app.mcp, NoArgs(), ctxs[0])["echo"]
    log = tmp_path / "audit.jsonl"
    env = {"X_AUDIT_LOG": str(log)}
    # As an MCP client's JSON-RPC line holding 1e999 reaches the call: a float infinity
    for given in ({"n": float("inf")}, {"nested": [1, {"m": float("-inf")}]}):
        refused = app._call_provided(provided, given, env=env)
        assert refused.exit_code == 2 and refused.error is not None
        assert "infinity" in refused.error.message
    assert app._call_provided(provided, {"n": 1e308}, env=env).ok
    # The mcp package reads a NaN word as nan: refused, and not called an overflow
    nan = app._call_provided(provided, {"nested": [float("nan")]}, env=env)
    assert nan.exit_code == 2 and nan.error is not None
    assert "overflow" not in nan.error.message and "nested/0" in nan.error.message
    logged = [e["args"] for e in strict_lines(log) if e["command"] == "mcp.serve"]
    assert logged == [
        {"tool": "echo", "arguments": {"n": "[UNPRINTABLE]"}},
        {"tool": "echo", "arguments": {"nested": [1, {"m": "[UNPRINTABLE]"}]}},
        {"tool": "echo", "arguments": {"n": 1e308}},
        {"tool": "echo", "arguments": {"nested": ["[UNPRINTABLE]"]}},
    ]
