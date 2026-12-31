"""A dataclass in a ``ctx.log`` field has its credential-named fields masked on the
stderr log line, as on the warning and error lines (REQ-F-034, #749)."""

import io
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import pytest

from treaty import App, Ctx, NoArgs


@dataclass
class Box:
    name: str
    password: str


@dataclass
class Outer:
    box: Box
    n: int


@dataclass
class Plain:
    name: str
    n: int


@dataclass
class Custom:
    password: str

    def __repr__(self) -> str:
        return f"<Custom {self.password}>"


@dataclass
class Hidden:
    name: str
    password: str = field(repr=False)


class Loud:
    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@dataclass
class Noisy:
    password: str
    loud: Loud


def fields() -> dict[str, object]:
    return {
        "box": Box("b", "hunter2"),
        "items": [{"box": Box("b", "hunter2")}],
        "outer": Outer(Box("b", "hunter2"), 1),
        "custom": Custom("hunter2"),
        "plain": Plain("b", 1),
        "hidden": Hidden("b", "hunter2"),
        "noisy": Noisy("hunter2", Loud()),
        "creds": {"password": "hunter2", "user": "u"},
    }


MASKED = "Box(name='b', password='[REDACTED]')"
LOGGED = {
    "box": MASKED,
    "items": [{"box": MASKED}],
    "outer": f"Outer(box={MASKED}, n=1)",
    "custom": "[REDACTED]",
    "plain": "Plain(name='b', n=1)",
    "hidden": "Hidden(name='b')",
    "noisy": "[UNPRINTABLE]",
    "creds": {"password": "[REDACTED]", "user": "u"},
}


Log = Callable[[Ctx], None]


def app_for(log: Log) -> App:
    app = App("probe", version="1.0.0")

    @app.command("show", description="Show", danger_level="safe", exit_codes=())
    def show(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        log(ctx)
        return {"n": 1}

    @app.command("tail", description="Tail", danger_level="safe", exit_codes=(), streaming=True)
    def tail(args: NoArgs, ctx: Ctx) -> Iterator[dict[str, int]]:
        log(ctx)
        yield {"n": 0}

    return app


def run(argv: list[str], log: Log) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = app_for(log).run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue(), err.getvalue()


def info(ctx: Ctx) -> None:
    ctx.log("x", **fields())


def test_issue_repro_the_log_line_masks_a_dataclass_password() -> None:
    def repro(ctx: Ctx) -> None:
        ctx.log("x", box=Box("b", "hunter2"))

    code, _, err = run(["show", "--format", "plain", "-v"], repro)
    assert code == 0
    assert "hunter2" not in err
    assert f"x box={MASKED}\n" in err


@pytest.mark.parametrize("argv", [["show"], ["tail", "--stream"]])
@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_the_machine_log_line_masks_dataclass_fields(argv: list[str], fmt: str) -> None:
    code, _, err = run([*argv, "--format", fmt, "-v"], info)
    assert code == 0
    assert "hunter2" not in err
    [record] = [json.loads(line) for line in err.splitlines() if '"level"' in line]
    assert record["fields"] == LOGGED


@pytest.mark.parametrize("argv", [["show"], ["tail", "--stream"]])
def test_the_plain_log_line_masks_dataclass_fields(argv: list[str]) -> None:
    code, _, err = run([*argv, "--format", "plain", "-v"], info)
    assert code == 0
    assert "hunter2" not in err
    assert f"box={MASKED} " in err
    assert f"outer=Outer(box={MASKED}, n=1) " in err
    assert "plain=Plain(name='b', n=1) " in err


@pytest.mark.parametrize(
    ("log", "argv"),
    [
        (lambda ctx: ctx.log_error("x", **fields()), []),
        (lambda ctx: ctx.debug("x", **fields()), ["--debug"]),
    ],
)
def test_every_level_masks_dataclass_fields(log: Log, argv: list[str]) -> None:
    code, _, err = run(["show", "--format", "ndjson", *argv], log)
    assert code == 0
    assert "hunter2" not in err
    [record] = [json.loads(line) for line in err.splitlines() if '"message":"x"' in line]
    assert record["fields"] == LOGGED
