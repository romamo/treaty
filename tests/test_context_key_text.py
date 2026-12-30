"""A context mapping with a key JSON can't spell prints that key as text at a terminal (#591)."""

import io
import json

from treaty import App, Ctx, NoArgs, ParseError


def run(context: dict[str, object]) -> tuple[int, str, str]:
    app = App("probe", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise ParseError("bad", context=context)

    out, err = io.StringIO(), io.StringIO()
    code = app.run(["go"], stdin=io.StringIO(""), stdout=out, stderr=err, env={}, isatty=True)
    return code, out.getvalue(), err.getvalue()


def test_issue_repro_a_tuple_key_prints_as_text() -> None:
    code, out, err = run({"where": {(1, 2): "x"}})
    assert code == 1 and out == ""
    assert '  where: {"(1, 2)": "x"}\n' in err


def test_a_key_json_rejects_prints_as_text_at_any_depth() -> None:
    code, _, err = run(
        {
            "top": [{(1,): "a"}, ({frozenset(): "b"},)],
            "deep": {"list": [{"inner": {(3, 4): [{(5,): None}]}}]},
        }
    )
    assert code == 1
    assert '  top: {"(1,)": "a"}, [{"frozenset()": "b"}]\n' in err
    assert '  deep: {"list": [{"inner": {"(3, 4)": [{"(5,)": null}]}}]}\n' in err


def test_keys_json_spells_print_as_before() -> None:
    context: dict[str, object] = {"spelled": {"s": 1, 2: 2, 1.5: 3, True: 4, None: 5}}
    code, _, err = run(context)
    assert code == 1
    expected = json.dumps(context["spelled"], ensure_ascii=False)
    assert expected == '{"s": 1, "2": 2, "1.5": 3, "true": 4, "null": 5}'
    assert f"  spelled: {expected}\n" in err
