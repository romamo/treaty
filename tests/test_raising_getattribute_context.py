"""A failure's context holding an object whose ``__getattribute__`` raises (#642): the
error path's type checks read its ``__class__`` through that user code, which crashed
``App.run`` itself. Each writes one envelope and returns an exit code"""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs, ParseError
from treaty._envelope import json_safe
from treaty._out import holds_external


class Boom:
    def __getattribute__(self, name: str) -> object:
        raise RuntimeError("boom")


@dataclass(frozen=True, slots=True)
class Early:
    n: int = Flag(default=0, description="N")

    def __post_init__(self) -> None:
        # A value only: a key that can't be read was already refused before #642
        raise ParseError("early", context={"v": Boom()})


def boom_app() -> App:
    app = App("runner", version="1.0.0")
    app.exit_code("FAILED", 80, description="Failed", retryable=False, side_effects="none")

    @app.command("parse", description="Parse", danger_level="safe", exit_codes=())
    def parse(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise ParseError("bad", context={"v": Boom()})

    @app.command("early", description="Early", danger_level="safe", exit_codes=())
    def early(args: Early, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=["FAILED"])
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("failed", context={"v": Boom()})

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = boom_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


def test_a_parse_error_after_start_whose_context_cannot_be_read_is_one_envelope() -> None:
    # Nothing proves it holds no treaty.External, so it counts as holding one
    code, out, err = run(["parse"])
    [line] = out.splitlines()
    envelope = json.loads(line)
    assert code == 1 and envelope["error"]["code"] == "INVALID_EXIT"
    assert "Traceback" not in err


def test_a_parse_error_before_start_whose_context_cannot_be_read_is_one_envelope() -> None:
    # Refused like a phase 1 context holding treaty.External (#640): nothing proves it
    # holds none
    code, out, err = run(["early"])
    [line] = out.splitlines()
    error = json.loads(line)["error"]
    assert code == 1 and error["code"] == "INVALID_EXIT" and error["phase"] == "validation"
    assert "Traceback" not in err


def test_a_declared_exit_whose_context_cannot_be_read_is_one_envelope() -> None:
    code, out, _ = run(["fail"])
    [line] = out.splitlines()
    assert code == 80 and json.loads(line)["ok"] is False


@pytest.mark.parametrize(("command", "expected"), [("parse", 1), ("early", 1), ("fail", 80)])
def test_plain_mode_writes_the_failure_and_returns_its_code(command: str, expected: int) -> None:
    code, out, _ = run([command, "--format", "plain"])
    assert code == expected and out == ""


def test_the_walk_and_the_json_writer_read_no_such_object_s_class() -> None:
    assert holds_external({"v": Boom()})
    assert holds_external({Boom(): 1})
    assert holds_external([Boom()])
    assert json_safe({"v": Boom(), Boom(): [Boom()]}) == {
        "v": "[UNPRINTABLE]",
        "[UNPRINTABLE]": ["[UNPRINTABLE]"],
    }
