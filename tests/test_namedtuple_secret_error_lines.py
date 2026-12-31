"""A namedtuple field named like a secret is masked on the stderr error lines of a
``ParseError``, an ``ARG_ERROR``, a ``VALIDATION_AFTER_START`` and an ``InputRequired``
(#764), and inside a dataclass in an ``Exit`` context or an audited argument. These paths
made the context JSON before the redaction by name read it, so the namedtuple was a plain
list whose field names were gone."""

import io
import json
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs, ParseError
from treaty._envelope import masked_by_name

Pair = namedtuple("Pair", ["token", "n"])
Point = namedtuple("Point", ["x", "y"])


@dataclass(frozen=True, slots=True)
class Out:
    n: int


@dataclass(frozen=True)
class Holder:
    p: object


@dataclass(frozen=True)
class RefusingArgs:
    kind: str = Flag(default="secret", description="Kind")

    def __post_init__(self) -> None:
        value = Pair("hunter2", 1) if self.kind == "secret" else Point("ok", 2)
        raise ParseError("bad", context={"p": value})


@dataclass(frozen=True)
class HeldArgs:
    user: str = Flag(default="u", description="User")

    def __post_init__(self) -> None:
        # An argument a handler's arguments hold as a dataclass holding a namedtuple
        object.__setattr__(self, "user", Holder(Pair("hunter2", 1)))


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("refuse", description="Refuse", danger_level="safe", exit_codes=())
    def refuse(args: RefusingArgs, ctx: Ctx) -> Out:
        return Out(1)

    @app.command("argerror", description="Arg", danger_level="safe", exit_codes=())
    def argerror(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.ARG_ERROR("bad", context={"p": Pair("hunter2", 1)})

    @app.command("late", description="Late", danger_level="safe", exit_codes=())
    def late(args: NoArgs, ctx: Ctx) -> Out:
        raise ParseError("bad", context={"p": Pair("hunter2", 1)})

    @app.command("ask", description="Ask", danger_level="safe", exit_codes=(), interactive=True)
    def ask(args: NoArgs, ctx: Ctx) -> Out:
        ctx.confirm(Pair("hunter2", 1))  # type: ignore[arg-type]
        return Out(1)

    @app.command("held", description="Held", danger_level="safe", exit_codes=("NOT_FOUND",))
    def held(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.NOT_FOUND("gone", context={"d": Holder(Pair("hunter2", 1))})

    @app.command("creds", description="Creds", danger_level="safe", exit_codes=())
    def creds(args: HeldArgs, ctx: Ctx) -> Out:
        return Out(1)

    return app


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    probe_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env or {}, isatty=False)
    return out.getvalue(), err.getvalue()


def error_line(err: str) -> dict[str, object]:
    [line] = [json.loads(line) for line in err.splitlines() if '"error"' in line]
    error = line["error"]
    assert isinstance(error, dict)
    return error


PATHS = [
    ("refuse", "ARG_ERROR", {"p": ["[REDACTED]", 1]}),
    ("argerror", "VALIDATION_AFTER_START", {"p": ["[REDACTED]", 1]}),
    ("late", "VALIDATION_AFTER_START", {"p": ["[REDACTED]", 1]}),
    ("ask", "INPUT_REQUIRED", {"prompt": ["[REDACTED]", 1], "flag": "yes"}),
    ("held", "NOT_FOUND", {"d": {"p": ["[REDACTED]", 1]}}),
]


@pytest.mark.parametrize(("command", "code", "context"), PATHS)
def test_the_ndjson_error_line_masks_a_namedtuple_field_named_like_a_secret(
    command: str, code: str, context: dict[str, object]
) -> None:
    _, err = run([command, "--format", "ndjson", "-vv"])
    error = error_line(err)
    assert (error["code"], error["context"]) == (code, context)
    # The debug lines beside it hold no secret either
    assert not [line for line in err.splitlines() if "hunter2" in line and '"error"' not in line]


@pytest.mark.parametrize(("command", "code", "context"), PATHS)
@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_the_error_lines_on_stderr_mask_a_namedtuple_field_named_like_a_secret(
    command: str, code: str, context: dict[str, object], fmt: str
) -> None:
    _, err = run([command, "--format", fmt, "-vv"])
    # ctx.confirm quotes its text in the message line: only the other lines are judged there
    lines = err.splitlines()
    assert not [line for line in lines if "hunter2" in line and "Command ask asks" not in line]
    if fmt == "plain":
        assert code in err


@pytest.mark.parametrize("command", ["refuse", "argerror", "late", "held"])
def test_stdout_keeps_a_namedtuple_field_named_like_a_secret(command: str) -> None:
    # stdout is no log layer: it is not redacted by name (REQ-F-034)
    out, _ = run([command, "--format", "json"])
    assert "hunter2" in out


def test_a_context_with_no_secret_named_field_is_written_as_before() -> None:
    _, err = run(["refuse", "--kind", "plain", "--format", "ndjson"])
    assert error_line(err)["context"] == {"p": ["ok", 2]}


def test_the_audit_entry_masks_a_namedtuple_inside_a_dataclass(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    run(["creds"], env={"PROBE_AUDIT_LOG": str(log)})
    assert "hunter2" not in log.read_text()
    assert json.loads(log.read_text())["args"]["user"] == {"p": ["[REDACTED]", 1]}


@dataclass
class Node:
    p: object
    next: object = None


@dataclass
class Broken:
    """A dataclass whose field read raises: its ``__getattribute__`` is user code"""

    p: object

    def __getattribute__(self, name: str) -> object:
        if name == "p":
            raise RuntimeError("no field")
        return object.__getattribute__(self, name)


def test_a_dataclass_is_walked_within_the_bounds() -> None:
    # A namedtuple inside a dataclass is masked; a field read that raises leaves the
    # dataclass to the conversion, a cycle is [CYCLE], and shared or deep values are cut
    assert masked_by_name(Holder(Pair("hunter2", 1)), walk_dataclasses=True) == {
        "p": Pair("[REDACTED]", 1)
    }
    broken = Broken(Pair("hunter2", 1))
    assert masked_by_name(broken, walk_dataclasses=True) is broken
    cyclic = Node(Pair("hunter2", 1))
    cyclic.next = cyclic
    assert masked_by_name(cyclic, walk_dataclasses=True) == {
        "p": Pair("[REDACTED]", 1),
        "next": "[CYCLE]",
    }
    shared: object = Holder(Pair("hunter2", 1))
    for _ in range(10):  # reaches the namedtuple 16**10 = 2**40 times, with no cycle
        shared = Holder([shared] * 16)
    shown = masked_by_name(shared, walk_dataclasses=True)
    assert isinstance(shown, dict)
    assert "..." in repr(shown)
    assert "hunter2" not in repr(shown)
    deep: object = Holder(Pair("hunter2", 1))
    for _ in range(5000):
        deep = Holder(deep)
    assert masked_by_name(deep, walk_dataclasses=True) is deep  # cut before the namedtuple


def test_a_dataclass_with_no_secret_named_field_is_left_as_it_is() -> None:
    plain = Holder(Point("ok", 2))
    assert masked_by_name(plain, walk_dataclasses=True) is plain
    # Without the walk, as json_safe writes a dataclass as its text, it is not entered
    held = Holder(Pair("hunter2", 1))
    assert masked_by_name(held) is held
