"""A ``str`` subclass mapping key whose own ``__str__`` returns other text is judged by
both texts (#694): the one ``json.dumps`` writes for it, its underlying string, and its
``str``. A key holding ``"password"`` whose ``__str__`` returns ``"x"`` still has its value
written ``[REDACTED]``, and so does one whose ``__str__`` names the secret instead."""

import copy
import io
import json
import pickle
from collections import OrderedDict, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

from treaty import App, Ctx, Exit, NoArgs, ParseError
from treaty._prompt import InputRequired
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


def raising_app(raise_it: str, context: dict[object, object]) -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        if raise_it == "ParseError":
            raise ParseError("bad", context=context)
        raise Exit.ARG_ERROR("bad", context=context)

    return app


def _raised(raise_it: str, context: dict[object, object], fmt: str) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    raising_app(raise_it, context).run(
        ["get", "--format", fmt],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return out.getvalue(), err.getvalue()


# A ParseError's context is made JSON before it is written: its keys are judged by both
# texts first, at the top and nested, and printed as before (#724)
RAISED_PLAIN_LINES = [
    ({Disguised("password"): WORD}, "  x: [REDACTED]\n"),
    ({"n": {Disguised("password"): WORD}}, '  n: {"x": "[REDACTED]"}\n'),
    ({Unprintable("password"): WORD}, "  [UNPRINTABLE]: [REDACTED]\n"),
    ({"n": {Unprintable("password"): WORD}}, '  n: {"[UNPRINTABLE]": "[REDACTED]"}\n'),
    ({Named("label"): WORD}, "  password: [REDACTED]\n"),
]

RAISED_NDJSON_CONTEXTS = [
    ({Disguised("password"): WORD}, {"x": "[REDACTED]"}),
    ({"n": {Disguised("password"): WORD}}, {"n": {"x": "[REDACTED]"}}),
    ({Unprintable("password"): WORD}, {"[UNPRINTABLE]": "[REDACTED]"}),
    ({"n": {Unprintable("password"): WORD}}, {"n": {"[UNPRINTABLE]": "[REDACTED]"}}),
    ({Named("label"): WORD}, {"password": "[REDACTED]"}),
]


def test_a_parse_error_context_key_secret_by_either_text_is_redacted_on_plain_lines() -> None:
    for raise_it in ("ParseError", "ARG_ERROR"):
        for context, line in RAISED_PLAIN_LINES:
            _, err = _raised(raise_it, context, "plain")
            assert WORD not in err, (raise_it, context)
            assert line in err, (raise_it, context)


def test_a_parse_error_context_key_secret_by_either_text_is_redacted_on_the_ndjson_line() -> None:
    for raise_it in ("ParseError", "ARG_ERROR"):
        for context, expected in RAISED_NDJSON_CONTEXTS:
            _, err = _raised(raise_it, context, "ndjson")
            assert WORD not in err, (raise_it, context)
            assert json.loads(err)["error"]["context"] == expected, (raise_it, context)


def test_a_parse_error_context_in_the_envelope_keeps_its_keys_and_values() -> None:
    # stdout is not redacted by name (REQ-F-034): the envelope writes what it wrote before
    for raise_it in ("ParseError", "ARG_ERROR"):
        out, _ = _raised(raise_it, {Disguised("password"): WORD, "n": {Disguised("k"): 1}}, "json")
        envelope: Any = json.loads(out)
        assert envelope["error"]["context"] == {"x": WORD, "n": {"x": 1}}, raise_it


def test_a_parse_error_context_key_inside_a_list_is_judged_by_both_texts() -> None:
    context: dict[object, object] = {"n": [{Disguised("password"): WORD}, ({"k": 1},)]}
    _, err = _raised("ParseError", context, "ndjson")
    assert WORD not in err
    assert json.loads(err)["error"]["context"] == {"n": [{"x": "[REDACTED]"}, [{"k": 1}]]}


class Nested(Enum):
    MAPPING = {Disguised("password"): WORD}  # noqa: RUF012 - an enum member's value


class Items(list[object]):
    """A list subclass, walked by json_safe as a list"""


class Hashable(dict[object, object]):
    """A mapping a set can hold"""

    def __hash__(self) -> int:  # type: ignore[override]
        return id(self)


def test_a_parse_error_key_in_any_container_json_safe_walks_is_judged_by_both_texts() -> None:
    # json_safe walks any Mapping, list, tuple or set, and an enum member's value: a key
    # inside one is judged as one in a dict is, as an Exit's context is (#724)
    inner: dict[object, object] = {Disguised("password"): WORD}
    for nested in (
        OrderedDict(inner),
        defaultdict(int, inner),
        MappingProxyType(inner),
        Items([inner]),
        Nested.MAPPING,
        frozenset({Hashable(inner)}),
    ):
        for raise_it in ("ParseError", "ARG_ERROR"):
            for fmt in ("plain", "ndjson"):
                _, err = _raised(raise_it, {"n": nested}, fmt)
                assert WORD not in err, (raise_it, fmt, type(nested))


def test_a_parse_error_envelope_with_a_judged_key_copies_and_pickles() -> None:
    # app.call hands the envelope to the caller: a key judged by its other text still
    # copies and pickles as the plain str key it was before (#724)
    context: dict[object, object] = {Disguised("password"): WORD}
    envelope = raising_app("ParseError", context).call("get", {})
    assert envelope.error is not None
    for copied in (copy.deepcopy(envelope), pickle.loads(pickle.dumps(envelope))):  # noqa: S301
        assert copied.error is not None
        assert copied.error.context == envelope.error.context


@dataclass(frozen=True, slots=True)
class RefusedArgs:
    def __post_init__(self) -> None:
        raise ParseError("bad", context={Disguised("password"): WORD, "n": {Disguised("k"): 1}})


def test_an_args_parse_error_context_key_is_judged_by_both_texts_on_stderr() -> None:
    # An args __post_init__ is user code too: its ParseError's context is made JSON as a
    # handler's is, and its keys are judged before (#724)
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: RefusedArgs, ctx: Ctx) -> dict[str, bool]:
        return {}

    lines: dict[str, str] = {}
    for fmt in ("plain", "ndjson"):
        err = io.StringIO()
        app.run(
            ["get", "--format", fmt],
            stdin=io.StringIO(),
            stdout=io.StringIO(),
            stderr=err,
            env={},
            isatty=False,
        )
        lines[fmt] = err.getvalue()
    assert "  x: [REDACTED]\n" in lines["plain"]
    assert '  n: {"x": 1}\n' in lines["plain"]
    reported: Any = json.loads(lines["ndjson"])
    assert reported["error"]["context"] == {"x": "[REDACTED]", "n": {"x": 1}}


class EqualKeys(Mapping[object, object]):
    """A mapping whose keys ``True`` and ``1`` are equal, as a dict's can't be"""

    def __getitem__(self, key: object) -> object:
        return WORD if isinstance(key, str) else 0

    def __len__(self) -> int:
        return 3

    def __iter__(self) -> Any:
        return iter([True, 1, Disguised("password")])


def test_a_parse_error_key_beside_two_equal_kept_keys_is_judged_by_both_texts() -> None:
    # json_safe keeps a True and a 1 key as they are: the second is written as its text,
    # never over the first, so each entry is still beside the one it was made from
    for fmt in ("plain", "ndjson"):
        _, err = _raised("ParseError", {"n": EqualKeys()}, fmt)
        assert WORD not in err, fmt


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


def input_app(context: dict[object, object]) -> App:
    app = App("probe", version="1.0.0")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise InputRequired("NEEDS_ANSWER", "need", suggestion="pass --yes", context=context)

    return app


def _asked(context: dict[object, object], fmt: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = input_app(context).run(
        ["get", "--format", fmt],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return code, out.getvalue(), err.getvalue()


def test_an_input_required_context_key_secret_by_either_text_is_redacted_on_stderr() -> None:
    # An InputRequired's context is made JSON before it is written, as a ParseError's: its
    # keys are judged by both texts first, at the top and nested (issue 732)
    for context, line in RAISED_PLAIN_LINES:
        _, _, err = _asked(context, "plain")
        assert WORD not in err, context
        assert line in err, context
    for context, expected in RAISED_NDJSON_CONTEXTS:
        _, _, err = _asked(context, "ndjson")
        assert WORD not in err, context
        assert json.loads(err)["error"]["context"] == expected, context
    inner: dict[object, object] = {Disguised("password"): WORD}
    for nested in (OrderedDict(inner), [inner], Nested.MAPPING):
        for fmt in ("plain", "ndjson"):
            _, _, err = _asked({"n": nested}, fmt)
            assert WORD not in err, (fmt, type(nested))


def test_an_input_required_envelope_and_exit_code_stay_as_they_were() -> None:
    # stdout is not redacted by name (REQ-F-034): the envelope writes what it wrote before
    code, out, _ = _asked({Disguised("password"): WORD, "n": {Disguised("k"): 1}}, "json")
    envelope: Any = json.loads(out)
    assert code == 4
    assert envelope["error"]["context"] == {"x": WORD, "n": {"x": 1}}
