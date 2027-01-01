"""An Enum member whose own ``value`` property raises: the read is user code (#797). In an
error's context the member is written ``[UNPRINTABLE]`` and the Exit keeps its own
envelope; in a command's data it is refused, never a ``HANDLER_CRASHED``."""

import io
import json
from enum import Enum, Flag, IntEnum, StrEnum

import pytest

from treaty import App, Ctx, Exit, FrameworkCode, NoArgs


class Spoiled(Enum):
    A = 1

    @property
    def value(self) -> object:
        raise RuntimeError("no value")


class Level(IntEnum):
    LOW = 1


class Mode(StrEnum):
    FAST = "fast"


class Perm(Flag):
    R = 1


def exit_app(member: object) -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("gone", context={"m": member, "ok": 1})

    return app


def run(app: App, fmt: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["get", "--format", fmt], stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False
    )
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_a_declared_exit_with_a_member_whose_value_raises(fmt: str) -> None:
    code, out, err = run(exit_app(Spoiled.A), fmt)
    # ndjson writes the error as one JSON line on stderr
    [line] = (out if fmt == "json" else err).splitlines()
    envelope = json.loads(line)
    assert code == FrameworkCode.NOT_FOUND
    assert envelope["error"]["code"] == "NOT_FOUND"
    assert envelope["error"]["context"] == {"m": "[UNPRINTABLE]", "ok": 1}
    assert "Traceback" not in err


def test_a_declared_exit_with_a_member_whose_value_raises_in_plain_format() -> None:
    code, _, err = run(exit_app(Spoiled.A), "plain")
    assert code == FrameworkCode.NOT_FOUND
    assert "probe: NOT_FOUND: Gone.\n" in err
    assert "  m: [UNPRINTABLE]\n" in err
    assert "Traceback" not in err


@pytest.mark.parametrize(("member", "written"), [(Level.LOW, 1), (Mode.FAST, "fast"), (Perm.R, 1)])
def test_members_whose_value_reads_are_written_as_before(member: object, written: object) -> None:
    code, out, _ = run(exit_app(member), "json")
    assert code == FrameworkCode.NOT_FOUND
    assert json.loads(out)["error"]["context"] == {"m": written, "ok": 1}


def test_output_data_holding_a_member_whose_value_raises_is_refused() -> None:
    # Data has no placeholder: refused as a value the serializer can't write (#805, #709)
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"v": Spoiled.A}

    out = io.StringIO()
    code = app.run(
        ["get"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    error = json.loads(out.getvalue())["error"]
    assert code != 0
    assert error["code"] == "INVALID_OUTPUT"
    assert "Spoiled member whose value raises" in error["message"]
    assert "[UNPRINTABLE]" not in out.getvalue()
