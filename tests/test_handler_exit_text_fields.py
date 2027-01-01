"""A handler's ``treaty.Exit`` whose ``detail``, ``suggestion`` or ``fix_required`` is
not text, such as an int or an object whose ``__str__`` raises, is refused with one
``INVALID_EXIT`` envelope, not written as given or a crash of treaty, as a phase 1
``ParseError``'s message and suggestion are (#619, #622, #686)."""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag

FIELDS = ("detail", "suggestion", "fix_required")


class Unprintable:
    def __str__(self) -> str:
        raise RuntimeError("no text for this one")


VALUES: dict[str, object] = {"int": 123, "unprintable": Unprintable()}


@dataclass(frozen=True, slots=True)
class FieldArgs:
    field: str = Flag(description="The field that carries the value")
    value: str = Flag(description="The value's kind")


def make_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=["PRECONDITION"])
    def exit_(args: FieldArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.PRECONDITION("blocked", **{args.field: VALUES[args.value]})

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = make_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("value", sorted(VALUES))
@pytest.mark.parametrize("field", FIELDS)
def test_an_exit_field_that_is_not_text_is_invalid_exit_in_json(field: str, value: str) -> None:
    code, out, err = run(["exit", "--field", field, "--value", value, "--format", "json"])
    assert "Traceback" not in err
    lines = out.splitlines()
    assert len(lines) == 1
    envelope = json.loads(lines[0])
    error = envelope["error"]
    assert code == 1 and envelope["meta"]["exit_code"] == 1
    assert error["code"] == "INVALID_EXIT" and error["phase"] == "execution"
    message = str(error["message"])
    assert "Command exit " in message and field in message and "not text" in message


@pytest.mark.parametrize("value", sorted(VALUES))
@pytest.mark.parametrize("field", FIELDS)
def test_an_exit_field_that_is_not_text_is_invalid_exit_in_plain(field: str, value: str) -> None:
    code, out, err = run(["exit", "--field", field, "--value", value, "--format", "plain"])
    assert code == 1 and "Traceback" not in err
    assert "INVALID_EXIT" in out + err and f"{field} is not text" in out + err


@pytest.mark.parametrize("field", FIELDS)
def test_an_exit_field_that_is_text_still_goes_out(field: str) -> None:
    out = io.StringIO()
    app = App("probe", version="1.0.0")

    @app.command("exit", description="Exit", danger_level="safe", exit_codes=["PRECONDITION"])
    def exit_(args: FieldArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.PRECONDITION("blocked", **{field: "do this"})

    code = app.run(
        ["exit", "--field", field, "--value", "text"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    error = json.loads(out.getvalue().splitlines()[-1])["error"]
    assert code != 0 and error["code"] == "PRECONDITION" and error[field] == "do this"
