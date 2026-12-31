"""A ``str`` subclass mapping key whose own ``__str__`` returns other text is judged by
both texts (#694): the one ``json.dumps`` writes for it, its underlying string, and its
``str``. A key holding ``"password"`` whose ``__str__`` returns ``"x"`` still has its value
written ``[REDACTED]``, and so does one whose ``__str__`` names the secret instead."""

import io
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from treaty import App, Ctx, Exit, NoArgs, ParseError
from treaty._redact import scrub, scrub_fields
from treaty._scalars import ScalarRegistry
from treaty._schema import audit_jsonable, to_jsonable

WORD = "hunter2"


class Disguised(str):
    """A key whose text names a secret, though its ``__str__`` does not"""

    __slots__ = ()

    def __str__(self) -> str:
        return "x"


class Named(str):
    """A key whose ``__str__`` names a secret, though its text does not"""

    __slots__ = ()

    def __str__(self) -> str:
        return "password"


class Unprintable(str):
    """A key whose text names a secret and whose ``__str__`` raises (#585)"""

    __slots__ = ()

    def __str__(self) -> str:
        raise ValueError("no text")


def exit_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context={"n": {Disguised("password"): WORD}})

    return app


def test_a_disguised_nested_context_key_is_redacted_on_the_plain_stderr_lines() -> None:
    err = io.StringIO()
    exit_app().run(
        ["get", "--format", "plain"],
        stdin=io.StringIO(),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert WORD not in err.getvalue()
    assert '  n: {"password": "[REDACTED]"}\n' in err.getvalue()


def context_app(context: dict[object, object]) -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=("NOT_FOUND",))
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context=context)

    return app


def _stderr(context: dict[object, object], fmt: str) -> str:
    err = io.StringIO()
    context_app(context).run(
        ["get", "--format", fmt],
        stdin=io.StringIO(),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    return err.getvalue()


# Each direction, at the top and nested: the key is printed as it always was, its value
# masked whichever of its texts names the secret (#708)
PLAIN_LINES = [
    ({Named("label"): WORD}, "  password: [REDACTED]\n"),
    ({Disguised("password"): WORD}, "  x: [REDACTED]\n"),
    ({"n": {Named("label"): WORD}}, '  n: {"label": "[REDACTED]"}\n'),
    ({"n": {Disguised("password"): WORD}}, '  n: {"password": "[REDACTED]"}\n'),
]


def test_a_str_subclass_context_key_secret_by_either_text_is_redacted_on_plain_lines() -> None:
    for context, line in PLAIN_LINES:
        err = _stderr(context, "plain")
        assert WORD not in err, context
        assert line in err, context


NDJSON_CONTEXTS = [
    ({Named("label"): WORD}, {"password": "[REDACTED]"}),
    ({Disguised("password"): WORD}, {"x": "[REDACTED]"}),
    ({"n": {Named("label"): WORD}}, {"n": {"password": "[REDACTED]"}}),
    ({"n": {Disguised("password"): WORD}}, {"n": {"x": "[REDACTED]"}}),
]


def test_a_str_subclass_context_key_secret_by_either_text_is_redacted_on_the_ndjson_line() -> None:
    for context, expected in NDJSON_CONTEXTS:
        err = _stderr(context, "ndjson")
        assert WORD not in err, context
        assert json.loads(err)["error"]["context"] == expected, context


def test_a_top_level_key_whose_str_raises_prints_unprintable_on_the_plain_lines() -> None:
    # Its __str__ is user code: the line names it [UNPRINTABLE], as the ndjson line does,
    # and the run still ends with its error written, never the exception (#585, #708)
    err = _stderr({Unprintable("password"): WORD}, "plain")
    assert err == "probe: NOT_FOUND: Missing.\n  [UNPRINTABLE]: [REDACTED]\n"


def test_ordinary_context_keys_print_as_before_on_both_stderr_paths() -> None:
    context: dict[object, object] = {"password": WORD, "plain": "ok", "n": {"token": 1, "k": 2}}
    assert _stderr(context, "plain") == (
        "probe: NOT_FOUND: Missing.\n"
        "  password: [REDACTED]\n"
        "  plain: ok\n"
        '  n: {"token": "[REDACTED]", "k": 2}\n'
    )
    assert json.loads(_stderr(context, "ndjson"))["error"]["context"] == {
        "password": "[REDACTED]",
        "plain": "ok",
        "n": {"token": "[REDACTED]", "k": 2},
    }


def warn_app(context: dict[Any, object]) -> App:
    app = App("probe", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.warn("NAMED", "w", **context)
        return {"ok": True}

    @app.command("tail", description="Tail", danger_level="safe", exit_codes=(), streaming=True)
    def tail(args: NoArgs, ctx: Ctx) -> Iterator[dict[str, bool]]:
        ctx.warn("NAMED", "w", **context)
        yield {"ok": True}

    return app


def _warning_line(context: dict[Any, object], argv: list[str]) -> str:
    err = io.StringIO()
    warn_app(context).run(
        [*argv, "--format", "ndjson"],
        stdin=io.StringIO(),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    return err.getvalue()


WARN_ARGVS = [["go"], ["tail", "--stream"]]


def test_a_str_subclass_warning_key_secret_by_either_text_is_redacted_on_the_ndjson_line() -> None:
    # The key is judged by both texts before json_safe writes it by its str (#733)
    for argv in WARN_ARGVS:
        for context, expected in NDJSON_CONTEXTS:
            err = _warning_line(context, argv)
            assert WORD not in err, (argv, context)
            assert json.loads(err)["context"] == expected, (argv, context)


def test_a_warning_key_whose_str_raises_is_unprintable_and_masked_on_the_ndjson_line() -> None:
    err = _warning_line({Unprintable("password"): WORD}, ["go"])
    assert json.loads(err) == {
        "code": "NAMED",
        "message": "w",
        "context": {"[UNPRINTABLE]": "[REDACTED]"},
    }


def test_ordinary_and_harmless_warning_keys_print_as_before_on_the_ndjson_line() -> None:
    context: dict[Any, object] = {
        "password": WORD,
        Disguised("label"): "ok",
        "n": {"token": 1, Disguised("k"): 2},
    }
    for argv in WARN_ARGVS:
        assert json.loads(_warning_line(context, argv))["context"] == {
            "password": "[REDACTED]",
            "x": "ok",
            "n": {"token": "[REDACTED]", "x": 2},
        }


def test_the_envelope_warning_keeps_a_disguised_key_value() -> None:
    # stdout is not redacted by name (REQ-F-034): the envelope's context is as before
    envelope = warn_app({Disguised("password"): WORD}).call("go", {})
    assert envelope.warnings[0].context == {"x": WORD}


class Refusing:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={Disguised("password"): WORD, "n": {Disguised("token"): 1}})


def test_a_disguised_context_key_of_an_exec_fallback_refusal_is_redacted_in_json() -> None:
    out = io.StringIO()
    App("bean", version="1.0.0", exec_fallback=Refusing()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps({"_cmd": "old"}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    envelope: Any = json.loads(out.getvalue())
    assert WORD not in out.getvalue()
    # json_safe writes the key by its str; the value under it is what was masked
    assert envelope["error"]["context"] == {"x": "[REDACTED]", "n": {"x": "[REDACTED]"}}


def test_the_walk_masks_a_key_secret_by_either_text() -> None:
    for key in (Disguised("password"), Named("label"), Unprintable("password")):
        assert scrub_fields({key: WORD}) == {key: "[REDACTED]"}
        assert scrub("", {"n": {key: WORD}}) == {"n": {key: "[REDACTED]"}}
    assert scrub_fields({Disguised("label"): WORD}) == {Disguised("label"): WORD}


def _audited(value: object) -> object:
    return scrub("tree", audit_jsonable("tree", value, ScalarRegistry(), base=Path("/")))


def _scrubbed(value: object) -> object:
    return scrub("tree", to_jsonable(value, ScalarRegistry(), base=Path("/")))


def test_an_audit_entry_masks_a_disguised_key_and_counts_it_as_scrub_does() -> None:
    # The budgeted conversion masks it unwalked, as scrub does (#613): the value after it
    # is still written in full
    value = {Disguised("password"): list(range(20_000)), "after": "kept"}
    assert _audited(value) == _scrubbed(value)
    assert _audited(value) == {"password": "[REDACTED]", "after": "kept"}
