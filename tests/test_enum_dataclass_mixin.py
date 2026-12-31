"""#712: a member of an Enum with a dataclass mixin is written as any member is, its value
converted, and a member whose value has no JSON form is refused, never a crash"""

import io
import json
from dataclasses import dataclass
from enum import Enum, IntEnum, StrEnum

import pytest

from treaty import App, Ctx, Exit, NoArgs


@dataclass(frozen=True)
class Point:
    x: int


class Corner(Point, Enum):
    ORIGIN = 0
    ONE = 1


class Opaque(Enum):
    THING = object()


class Color(Enum):
    RED = "red"


class Level(IntEnum):
    HIGH = 2


class Mode(StrEnum):
    FAST = "fast"


def enum_app() -> App:
    app = App("enums", version="1.0.0")

    @app.command("mixin", description="Mixin", danger_level="safe", exit_codes=())
    def mixin(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"corner": Corner.ONE, "corners": [Corner.ORIGIN]}

    @app.command("opaque", description="Opaque", danger_level="safe", exit_codes=())
    def opaque(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"rows": [{"thing": Opaque.THING}]}

    @app.command("plain", description="Plain", danger_level="safe", exit_codes=())
    def plain(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"color": Color.RED, "level": Level.HIGH, "mode": Mode.FAST}

    @app.command("raised", description="Raised", danger_level="safe",
                 exit_codes=("CONFLICT",))  # fmt: skip
    def raised(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        raise Exit.CONFLICT("taken", code="TAKEN", data={"corner": Corner.ONE},
                            context={"corner": Corner.ONE})  # fmt: skip

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = enum_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_dataclass_mixin_member_is_written_as_its_value(fmt: str) -> None:
    code, out, err = run(["mixin", "--format", fmt])
    assert code == 0, err
    if fmt == "json":
        assert json.loads(out)["data"] == {"corner": {"x": 1}, "corners": [{"x": 0}]}
    else:
        assert "corner.x: 1" in out


def test_a_member_whose_value_has_no_json_form_is_refused_with_its_path() -> None:
    code, out, _ = run(["opaque"])
    error = json.loads(out)["error"]
    assert code == 1 and error["code"] == "INVALID_OUTPUT"
    assert error["context"]["path"] == "rows[0].thing"


def test_a_dataclass_mixin_member_in_an_exits_data_and_context_is_its_value() -> None:
    code, out, err = run(["raised"])
    envelope = json.loads(out)
    assert envelope["error"]["code"] == "TAKEN", err
    assert envelope["data"] == {"corner": {"x": 1}}
    assert envelope["error"]["context"] == {"corner": {"x": 1}}


def test_plain_int_and_str_enum_members_are_written_as_before() -> None:
    code, out, _ = run(["plain"])
    assert code == 0
    assert json.loads(out)["data"] == {"color": "red", "level": 2, "mode": "fast"}
