"""A namedtuple held in a dataclass's field has its secret-named field masked on every
log layer a namedtuple held directly has (#798): a ``ctx.log`` field, the ``--format
ndjson`` warning line, an ``Exit`` context's stderr lines, and the audit log. The walk
that masks by name did not enter a dataclass, and the conversion after it writes the
namedtuple as a plain list, or the dataclass as its text, with the secret in it."""

import io
import json
from collections import namedtuple
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs

Pair = namedtuple("Pair", ["token", "n"])
Point = namedtuple("Point", ["x", "y"])


@dataclass
class Box:
    p: Pair


@dataclass(frozen=True, slots=True)
class Frozen:
    p: Pair
    label: str = "f"


@dataclass(eq=False)
class Node:
    p: Pair
    me: object = None


@dataclass
class Link:
    inner: object


@dataclass
class Wide:
    items: list[object] = field(default_factory=list)


@dataclass
class Unread:
    p: Pair

    def __getattribute__(self, name: str) -> object:
        if name == "p":
            raise RuntimeError("no p")
        return object.__getattribute__(self, name)


@dataclass(frozen=True, slots=True)
class Out:
    n: int


@dataclass(frozen=True)
class BoxArgs:
    user: str = Flag(default="u", description="User")

    def __post_init__(self) -> None:
        # An argument a handler's arguments hold as a dataclass
        object.__setattr__(self, "user", Box(Pair("hunter2", 1)))


def chain(value: object, levels: int) -> object:
    for _ in range(levels):
        value = Link(value)
    return value


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("log", description="Log", danger_level="safe", exit_codes=())
    def log(args: NoArgs, ctx: Ctx) -> Out:
        ctx.log(
            "seen",
            b=Box(Pair("hunter2", 1)),
            f=Frozen(Pair("hunter2", 2)),
            plain=Box(Point("ok", 2)),
            deep={"in": [Box(Pair("hunter2", 3))]},
            cls=Box,
        )
        return Out(1)

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> Out:
        ctx.warn("BOXED", "w", b=Box(Pair("hunter2", 1)), plain=Box(Point("ok", 2)))
        return Out(1)

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.NOT_FOUND(
            "gone", context={"b": Box(Pair("hunter2", 1)), "plain": Box(Point("ok", 2))}
        )

    @app.command("bounds", description="Bounds", danger_level="safe", exit_codes=())
    def bounds(args: NoArgs, ctx: Ctx) -> Out:
        node = Node(Pair("hunter2", 1))
        node.me = node  # a dataclass holding itself
        wide = Wide([0] * 10_000 + [Pair("hunter2", 1)])  # past the node budget
        ctx.log(
            "bounded",
            node=node,
            shallow=chain(Pair("hunter2", 1), 40),  # past the depth limit
            deep=chain(Pair("hunter2", 1), 5000),
            wide=wide,
            unread=Unread(Pair("hunter2", 1)),
        )
        ctx.warn("UNREAD", "w", unread=Unread(Pair("hunter2", 1)))
        return Out(1)

    @app.command("creds", description="Creds", danger_level="safe", exit_codes=())
    def creds(args: BoxArgs, ctx: Ctx) -> Out:
        return Out(1)

    @app.command("spent", description="Spent", danger_level="safe", exit_codes=())
    def spent(args: NoArgs, ctx: Ctx) -> Out:
        # The walk spends 4 values on each Box, json_safe 1 on its text: the walk runs out
        # before the namedtuple, outside any dataclass, where json_safe still writes it
        boxes: list[object] = [Box(Point(0, 0)) for _ in range(2000)]
        ctx.log("spent", v=[*boxes, *[0] * 5000, Pair("hunter2", 1)])
        return Out(1)

    return app


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    app = probe_app()
    code = app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env or {}, isatty=False)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("command", ["log", "warn", "fail"])
@pytest.mark.parametrize("fmt", ["ndjson", "plain"])
@pytest.mark.parametrize("verbosity", [[], ["-vv"]])
def test_a_dataclass_held_namedtuples_secret_named_field_is_masked(
    command: str, fmt: str, verbosity: list[str]
) -> None:
    code, _, err = run([command, "--format", fmt, *verbosity])
    assert code in (0, 5)
    assert "hunter2" not in err
    if command == "log":  # a ctx.log line at info is written from -v up
        assert ("seen" in err) is bool(verbosity)


def test_a_log_field_writes_a_masked_dataclass_as_its_text() -> None:
    _, _, err = run(["log", "--format", "ndjson", "-vv"])
    [line] = [json.loads(line) for line in err.splitlines() if '"seen"' in line]
    # Still the dataclass's text, only the secret-named item masked; one with no such
    # field, and a dataclass class, are written as before
    assert line["fields"] == {
        "b": "Box(p=Pair(token='[REDACTED]', n=1))",
        "f": "Frozen(p=Pair(token='[REDACTED]', n=2), label='f')",
        "plain": "Box(p=Point(x='ok', y=2))",
        "deep": {"in": ["Box(p=Pair(token='[REDACTED]', n=3))"]},
        "cls": str(Box),
    }


def test_the_ndjson_warning_line_masks_a_dataclass_held_namedtuple() -> None:
    _, _, err = run(["warn", "--format", "ndjson"])
    [warning] = [json.loads(line) for line in err.splitlines()]
    assert warning["context"] == {
        "b": "Box(p=Pair(token='[REDACTED]', n=1))",
        "plain": "Box(p=Point(x='ok', y=2))",
    }


def test_the_ndjson_error_line_masks_a_dataclass_held_namedtuple() -> None:
    code, _, err = run(["fail", "--format", "ndjson"])
    [line] = [json.loads(line) for line in err.splitlines() if '"error"' in line]
    assert (code, line["error"]["context"]) == (
        5,
        {"b": {"p": ["[REDACTED]", 1]}, "plain": {"p": ["ok", 2]}},
    )


def test_stdout_keeps_a_dataclass_held_namedtuple() -> None:
    # stdout is no log layer: it is not redacted by name (REQ-F-034)
    _, out, _ = run(["fail", "--format", "json"])
    assert json.loads(out)["error"]["context"] == {
        "b": {"p": ["hunter2", 1]},
        "plain": {"p": ["ok", 2]},
    }
    _, out, _ = run(["warn", "--format", "json"])
    assert json.loads(out)["warnings"][0]["context"] == {
        "b": "Box(p=Pair(token='hunter2', n=1))",
        "plain": "Box(p=Point(x='ok', y=2))",
    }


def test_a_dataclass_is_walked_within_the_bounds_and_written() -> None:
    # A dataclass holding itself, nesting past the depth limit, a dataclass past the node
    # budget, and one whose field read raises are written, never raised nor in clear
    code, _, err = run(["bounds", "--format", "ndjson", "-vv"])
    assert code == 0
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines() if '"bounded"' in line]
    assert line["fields"]["node"] == "Node(p=Pair(token='[REDACTED]', n=1), me='[CYCLE]')"
    assert "..." in line["fields"]["shallow"]
    assert line["fields"]["unread"] == "[UNPRINTABLE]"
    [warning] = [json.loads(line) for line in err.splitlines() if '"UNREAD"' in line]
    assert warning["context"] == {"unread": "[UNPRINTABLE]"}


@pytest.mark.parametrize("fmt", ["ndjson", "plain"])
def test_a_budget_spent_in_dataclasses_still_masks_what_follows(fmt: str) -> None:
    code, _, err = run(["spent", "--format", fmt, "-vv"])
    assert code == 0
    assert "spent" in err
    assert "hunter2" not in err


def test_the_plain_log_line_stays_bounded() -> None:
    code, _, err = run(["bounds", "--format", "plain", "-vv"])
    assert code == 0
    assert "hunter2" not in err


def test_the_audit_entry_masks_a_dataclass_held_namedtuple(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    run(["creds"], env={"PROBE_AUDIT_LOG": str(log)})
    assert "hunter2" not in log.read_text()
    assert json.loads(log.read_text())["args"]["user"] == {"p": ["[REDACTED]", 1]}
