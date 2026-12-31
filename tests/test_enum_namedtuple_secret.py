"""A namedtuple held in an enum member's value has its secret-named field masked on every
log layer a namedtuple held directly has (#784): a ``ctx.log`` field, the ``--format
ndjson`` warning line, an ``Exit`` context's stderr lines, and the audit log. The member
is written as its value, a plain list whose field names were gone, after the walk that
masks by name."""

import io
import json
from collections import namedtuple
from dataclasses import dataclass
from enum import Enum, IntEnum, StrEnum
from pathlib import Path

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs

Pair = namedtuple("Pair", ["token", "n"])
Point = namedtuple("Point", ["x", "y"])


class K(Enum):
    A = Pair("hunter2", 1)
    B = Point("ok", 2)


class Level(IntEnum):
    HIGH = 3


class Color(StrEnum):
    RED = "red"


class Loop(Enum):
    A = [Pair("hunter2", 1)]


Loop.A.value.append(Loop.A)  # a member whose value holds the member itself


def nested(value: object, levels: int) -> object:
    for _ in range(levels):
        value = [value]
    return value


class Deep(Enum):
    A = nested(Pair("hunter2", 1), 5000)  # past the depth limit


class Raises(Enum):
    @property
    def value(self) -> object:  # type: ignore[override]
        raise RuntimeError("no value")


class Bad(Raises):
    A = 1


@dataclass(frozen=True, slots=True)
class Out:
    n: int


@dataclass(frozen=True)
class EnumArgs:
    user: str = Flag(default="u", description="User")

    def __post_init__(self) -> None:
        # An argument a handler's arguments hold as an enum member
        object.__setattr__(self, "user", K.A)


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("log", description="Log", danger_level="safe", exit_codes=())
    def log(args: NoArgs, ctx: Ctx) -> Out:
        ctx.log("seen", k=K.A, plain=K.B, deep={"in": K.A}, level=Level.HIGH, color=Color.RED)
        return Out(1)

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> Out:
        ctx.warn("ENUM", "w", k=K.A, plain=K.B)
        return Out(1)

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.NOT_FOUND("gone", context={"k": K.A, "plain": K.B})

    @app.command("bounds", description="Bounds", danger_level="safe", exit_codes=())
    def bounds(args: NoArgs, ctx: Ctx) -> Out:
        ctx.log("bounded", loop=Loop.A, deep=Deep.A, bad=Bad.A)
        return Out(1)

    @app.command("creds", description="Creds", danger_level="safe", exit_codes=())
    def creds(args: EnumArgs, ctx: Ctx) -> Out:
        return Out(1)

    return app


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    app = probe_app()
    code = app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env or {}, isatty=False)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("command", ["log", "warn", "fail"])
@pytest.mark.parametrize("fmt", ["ndjson", "plain"])
def test_an_enum_members_secret_named_field_is_masked(command: str, fmt: str) -> None:
    _, _, err = run([command, "--format", fmt, "-vv"])
    assert "hunter2" not in err
    assert err


def test_a_log_field_writes_a_masked_enum_member_as_its_value() -> None:
    _, _, err = run(["log", "--format", "ndjson", "-vv"])
    [line] = [json.loads(line) for line in err.splitlines() if '"seen"' in line]
    # Still the member's value as an array, only the secret-named item masked; a member
    # with no such field, an IntEnum, and a StrEnum are written as before
    assert line["fields"] == {
        "k": ["[REDACTED]", 1],
        "plain": ["ok", 2],
        "deep": {"in": ["[REDACTED]", 1]},
        "level": 3,
        "color": "red",
    }


def test_the_ndjson_warning_line_masks_an_enum_members_namedtuple() -> None:
    _, _, err = run(["warn", "--format", "ndjson"])
    [warning] = [json.loads(line) for line in err.splitlines()]
    assert warning["context"] == {"k": ["[REDACTED]", 1], "plain": ["ok", 2]}


def test_the_ndjson_error_line_masks_an_enum_members_namedtuple() -> None:
    code, _, err = run(["fail", "--format", "ndjson"])
    [line] = [json.loads(line) for line in err.splitlines() if '"error"' in line]
    assert (code, line["error"]["context"]) == (5, {"k": ["[REDACTED]", 1], "plain": ["ok", 2]})


def test_stdout_keeps_an_enum_members_namedtuple() -> None:
    # stdout is no log layer: it is not redacted by name (REQ-F-034)
    _, out, _ = run(["fail", "--format", "json"])
    assert json.loads(out)["error"]["context"] == {"k": ["hunter2", 1], "plain": ["ok", 2]}


def test_an_enum_members_value_stays_bounded_and_written() -> None:
    # A member whose value holds the member, a deep value, and a member whose value read
    # raises are walked within the bounds and written, not raised
    code, _, err = run(["bounds", "--format", "ndjson", "-vv"])
    assert code == 0
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines() if '"bounded"' in line]
    assert line["fields"]["loop"] == [["[REDACTED]", 1], "[CYCLE]"]
    assert line["fields"]["bad"] == "[UNPRINTABLE]"


def test_the_audit_entry_masks_an_enum_members_namedtuple(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    run(["creds"], env={"PROBE_AUDIT_LOG": str(log)})
    assert "hunter2" not in log.read_text()
    assert json.loads(log.read_text())["args"]["user"] == ["[REDACTED]", 1]
