"""A container subclass's own iteration is user code (#596): when its ``__iter__``,
``items()``, or ``__len__`` raises in an error's context, a warning's fields, or a value
being redacted, the value is written as ``[REDACTED]`` and the run keeps its declared
code and writes its envelope."""

import io
import json
from collections import namedtuple
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from treaty import App, Ctx, Exit, ParseError
from treaty._envelope import json_safe
from treaty._redact import redacted, scrub, scrub_fields

WORD = "sk_live_abcdef"


def redact(text: str) -> str:
    return text.replace(WORD, "[REDACTED]")


class SealedList(list[object]):
    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


class SealedTuple(tuple[object, ...]):
    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


class SealedSet(set[object]):
    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


class SealedDict(dict[str, object]):
    def items(self) -> object:  # type: ignore[override]
        raise RuntimeError("sealed")


class Lengthless(list[object]):
    """Iterates, but its ``__len__`` raises"""

    def __len__(self) -> int:
        raise RuntimeError("no length")


Pair = namedtuple("Pair", ["name", "values"])


def sealed() -> dict[str, object]:
    return {
        "list": SealedList([WORD]),
        "tuple": SealedTuple((WORD,)),
        "set": SealedSet({WORD}),
        "dict": SealedDict(word=WORD),
        "n": 1,
    }


PLACEHOLDERS = {
    "list": "[REDACTED]",
    "tuple": "[REDACTED]",
    "set": "[REDACTED]",
    "dict": "[REDACTED]",
    "n": 1,
}


@dataclass(frozen=True, slots=True)
class NoArgs:
    pass


def app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND(
            "gone",
            context={
                "list": SealedList([WORD]),
                "tuple": SealedTuple((WORD,)),
                "dict": SealedDict(word=WORD),
                "n": 1,
            },
        )

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.warn("ODD", "odd", **sealed())
        return {"ok": True}

    return app


def run(argv: list[str], application: App | None = None) -> tuple[int, dict[str, object]]:
    out = io.StringIO()
    code = (application or app()).run(argv, stdout=out, stderr=io.StringIO(), env={}, isatty=False)
    assert WORD not in out.getvalue()
    return code, json.loads(out.getvalue())


def test_an_exit_context_subclass_whose_iteration_raises_keeps_the_declared_code() -> None:
    code, envelope = run(["fail"])
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "NOT_FOUND"
    assert error["context"] == {
        "list": "[REDACTED]",
        "tuple": "[REDACTED]",
        "dict": "[REDACTED]",
        "n": 1,
    }
    assert code != 0


def test_a_warning_field_subclass_whose_iteration_raises_is_written_as_a_placeholder() -> None:
    code, envelope = run(["warn"])
    assert code == 0 and envelope["ok"] is True
    warnings = envelope["warnings"]
    assert isinstance(warnings, list)
    assert warnings[0]["code"] == "ODD"
    assert warnings[0]["context"] == PLACEHOLDERS
    assert json_safe(sealed()) == PLACEHOLDERS


def test_redaction_writes_a_subclass_whose_iteration_raises_as_a_placeholder() -> None:
    assert scrub("", sealed(), redact) == PLACEHOLDERS
    assert scrub_fields(sealed(), redact) == PLACEHOLDERS
    assert redacted(sealed(), redact) == PLACEHOLDERS


def test_redaction_survives_a_list_subclass_whose_len_raises() -> None:
    # Telling whether a namedtuple kept its items reads the list inside it again
    value = Pair("plain", Lengthless([WORD]))
    assert redacted(value, redact) == Pair("plain", ["[REDACTED]"])
    assert scrub("", value, redact) == Pair("plain", ["[REDACTED]"])


class SealedFallback:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError(
            "bad",
            context={"list": SealedList([payload["password"]]), "dict": SealedDict(a=1), "n": 1},
        )


def test_a_redacted_parse_error_context_keeps_its_code() -> None:
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=SealedFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    error = json.loads(out.getvalue())["error"]
    assert error["code"] == "ARG_ERROR"
    assert error["context"] == {"list": "[REDACTED]", "dict": "[REDACTED]", "n": 1}


class Spelled(list[object]):
    """A list subclass that iterates as a list does"""


def test_a_subclass_that_iterates_is_walked_as_its_items() -> None:
    value = {"list": Spelled([WORD, 1]), "n": 1}
    assert redacted(value, redact) == {"list": ["[REDACTED]", 1], "n": 1}
    assert scrub("", value, redact) == {"list": ["[REDACTED]", 1], "n": 1}
    assert json_safe(value) == {"list": [WORD, 1], "n": 1}
