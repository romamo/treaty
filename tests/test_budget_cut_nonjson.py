"""A declared exit's context past the node budget is still checked for what has no JSON
form (#705): past its 10,000th value the context is written ``...``, yet NaN, a non-str
key, an unregistered type, nesting past ``MAX_OUTPUT_DEPTH`` or a value that holds
itself there is refused with ``INVALID_EXIT``, as the same value before the budget is."""

import datetime as dt
import io
import json
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path

import pytest

from treaty import App, Ctx, Exit, NoArgs
from treaty._schema import MAX_OUTPUT_DEPTH

FLAT = 12_000


class Colour(Enum):
    RED = "red"


@dataclass(frozen=True, slots=True)
class Point:
    x: int
    y: int


class Slug(str):
    pass


def _nested(levels: int) -> object:
    value: object = 1
    for _ in range(levels):
        value = [value]
    return value


def _cycle() -> object:
    loop: list[object] = []
    loop.append(loop)
    return loop


def _run(late: object, *, before: bool = False) -> tuple[int, dict[str, object]]:
    app = App("probe", version="1.0.0")
    app.scalar(Slug, parse=Slug, serialize=lambda s: f"slug:{s}")

    @app.command("find", description="Find", danger_level="safe", exit_codes=("NOT_FOUND",))
    def find(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        flat = [late, *range(FLAT)] if before else [*range(FLAT), late]
        raise Exit.NOT_FOUND("bad", context={"flat": flat})

    out = io.StringIO()
    code = app.run(["find"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), isatty=False)
    error = json.loads(out.getvalue())["error"]
    assert isinstance(error, dict)
    return code, error


NO_JSON = {
    "nan": lambda: float("nan"),
    "int key": lambda: {1: "x"},
    "object": object,
    "nested nan": lambda: [{"a": (float("inf"),)}],
    "deep": lambda: _nested(MAX_OUTPUT_DEPTH + 5),
    "cycle": _cycle,
}


@pytest.mark.parametrize("name", NO_JSON)
def test_a_value_with_no_json_form_past_the_budget_is_refused(name: str) -> None:
    for before in (True, False):
        code, error = _run(NO_JSON[name](), before=before)
        assert error["code"] == "INVALID_EXIT", (name, before)
        assert code != 5


def test_the_depth_limit_past_the_budget_falls_where_it_does_before_it() -> None:
    # The context's dict and the flat list are two levels; the late value has the rest,
    # and the limit falls in the same place before the budget and past it
    for before in (True, False):
        _, error = _run(_nested(MAX_OUTPUT_DEPTH - 2), before=before)
        assert error["code"] == "NOT_FOUND", before
        _, error = _run(_nested(MAX_OUTPUT_DEPTH - 1), before=before)
        assert error["code"] == "INVALID_EXIT", before


def test_values_with_a_json_form_past_the_budget_are_still_cut() -> None:
    shared = [Point(1, 2)]
    late = {
        "enum": Colour.RED,
        "point": Point(1, 2),
        "scalar": Slug("a"),
        "path": Path("rel"),
        "decimal": Decimal("1.5"),
        "when": dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
        "bytes": b"\x00",
        "shared": [shared, shared],
        "none": None,
    }
    code, error = _run(late)
    assert error["code"] == "NOT_FOUND"
    assert code == 5
    context = error["context"]
    assert isinstance(context, dict)
    assert context["flat"][-1] == "..."
