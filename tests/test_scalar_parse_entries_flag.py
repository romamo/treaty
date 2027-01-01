"""A scalar's ``parse=`` that raises a ``ParseError`` with ``errors=`` entries naming no
flag reports those entries, each naming the flag, and never the flag as missing too
(#833)."""

import io
import json
from dataclasses import dataclass

from treaty import App, Ctx, Flag, ParseError


@dataclass(frozen=True, slots=True)
class Code:
    value: str


def parse_code(text: str) -> Code:
    if text == "bad":
        raise ParseError("bad code", errors=[ParseError("a"), ParseError("b")])
    if text == "named":
        raise ParseError(
            "bad code", errors=[ParseError("a", context={"flag": "other"}), ParseError("b")]
        )
    if text == "field":
        raise ParseError(
            "bad code", errors=[ParseError("a", context={"field": "other"}), ParseError("b")]
        )
    return Code(text)


@dataclass(frozen=True, slots=True)
class CodeArgs:
    code: Code = Flag(description="A code", env=("CODE",))


def errors_of(argv: list[str], env: dict[str, str]) -> list[dict[str, object]]:
    app = App("probe", version="1.0.0")
    app.scalar(Code, parse=parse_code)

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: CodeArgs, ctx: Ctx) -> dict[str, str]:
        return {"code": args.code.value}

    out = io.StringIO()
    code = app.run(
        [*argv, "--format", "json"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), env=env
    )
    error = json.loads(out.getvalue().splitlines()[0])["error"]
    assert code == 2 and error["code"] == "ARG_ERROR"
    items = error["errors"]
    assert isinstance(items, list)
    return items


def test_each_entry_names_the_flag_and_none_says_missing() -> None:
    items = errors_of(["go", "--code", "bad"], {})
    assert [item["message"] for item in items] == ["A.", "B."]
    assert [item["field"] for item in items] == ["code", "code"]


def test_from_the_variable_no_entry_says_missing() -> None:
    items = errors_of(["go"], {"PROBE_CODE": "bad"})
    assert items and [item.get("field") for item in items] == ["code"] * len(items)


def test_an_entry_naming_its_own_flag_keeps_it() -> None:
    items = errors_of(["go", "--code", "named"], {})
    assert [item["field"] for item in items] == ["other", "code"]


def test_an_entry_naming_its_own_field_keeps_it() -> None:
    items = errors_of(["go", "--code", "field"], {})
    assert [item["field"] for item in items] == ["other", "code"]
