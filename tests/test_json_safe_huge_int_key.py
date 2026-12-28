"""An error context keyed by an int too long for ``str()`` still writes its envelope
(#629): json_safe spelled every key with ``str()``, which raises past 4300 digits, so
``App.run`` raised instead of writing the envelope off a terminal."""

import io
import json

import pytest

from treaty import App, Ctx, NoArgs, ParseError
from treaty._envelope import json_safe

HUGE = 10**5000
DESCRIBED = f"an integer of {HUGE.bit_length()} bits"


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        ({"n": {HUGE: 1}}, {"n": {DESCRIBED: 1}}),
        ({HUGE: 1}, {DESCRIBED: 1}),
    ],
)
def test_a_huge_int_key_in_a_handler_error_context_writes_the_envelope(
    context: dict[object, object], expected: dict[str, object]
) -> None:
    app = App("probe", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise ParseError("bad", context=context)

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["go"], stdin=io.StringIO(""), stdout=out, stderr=err, env={}, isatty=False)
    assert code == 1
    assert json.loads(out.getvalue())["error"]["context"] == expected


def test_json_safe_keeps_an_ordinary_int_key_as_its_text() -> None:
    assert json_safe({7: "x", -2: "y", HUGE: "z"}) == {"7": "x", "-2": "y", DESCRIBED: "z"}
