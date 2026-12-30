"""A top-level context key that isn't text prints as the envelope spells it at a terminal (#628)."""

import io

import pytest

from treaty import App, Ctx, NoArgs, ParseError


def run(context: dict[object, object], *flags: str) -> tuple[int, str, str]:
    app = App("probe", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise ParseError("bad", context=context)

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        [*flags, "go"], stdin=io.StringIO(""), stdout=out, stderr=err, env={}, isatty=True
    )
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("flags", [(), ("--format", "plain")])
def test_issue_repro_an_int_key_prints(flags: tuple[str, ...]) -> None:
    code, out, err = run({5: "x"}, *flags)
    assert code == 1 and out == ""
    assert err.startswith("probe: VALIDATION_AFTER_START: Bad.\n")
    assert "  5: x\n" in err


@pytest.mark.parametrize("flags", [(), ("--format", "plain")])
def test_a_huge_int_key_and_a_tuple_key_print(flags: tuple[str, ...]) -> None:
    huge = 10**5000
    code, _, err = run({huge: "h", (1, 2): "t"}, *flags)
    assert code == 1
    assert f"  an integer of {huge.bit_length()} bits: h\n" in err
    assert "  (1, 2): t\n" in err


def test_a_secret_named_key_is_still_redacted_beside_an_int_key() -> None:
    code, _, err = run({5: "x", "password": "hunter2"})
    assert code == 1
    assert "hunter2" not in err
    assert "  password: [REDACTED]\n" in err
    assert "  5: x\n" in err
