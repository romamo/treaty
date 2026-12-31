"""A container nested deeper than the envelope's depth limit in an error's context is
redacted with the rest cut (#584): the envelope is still written, naming the error, the
deep part as ``...``, the marker ``json_safe`` writes there."""

import io
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from treaty import App, CliExit, Ctx, Exit, NoArgs, ParseError
from treaty._redact import redacted, scrub, scrub_fields
from treaty._schema import MAX_OUTPUT_DEPTH

WORD = "sk_live_abcdef"
LEVELS = 5_000


def redact(text: str) -> str:
    return text.replace(WORD, "[REDACTED]")


def nested(levels: int, inner: object) -> object:
    """``inner`` inside ``levels`` lists, built without recursing"""
    value = inner
    for _ in range(levels):
        value = [value]
    return value


def unrecursed[T](call: Callable[[], T]) -> T:
    """``call``'s result; a RecursionError fails the test without its thousand frames,
    which take pytest minutes to print"""
    try:
        return call()
    except RecursionError:
        raise AssertionError("RecursionError: the walk has no depth limit") from None


class DeepList:
    """An exec_fallback refusing with a list nested 5,000 levels, no cycle in it"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"deep": nested(LEVELS, payload["password"])})


def test_a_deep_list_in_an_exec_fallback_context_is_cut_and_written() -> None:
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    app = App("bean", version="1.0.0", exec_fallback=DeepList())
    code = unrecursed(
        lambda: app.run(
            ["exec"],
            stdin=io.StringIO(json.dumps(line) + "\n"),
            stdout=out,
            stderr=io.StringIO(),
            env={},
            isatty=False,
        )
    )
    assert code == 1  # exec's own exit code when a line failed
    assert WORD not in out.getvalue()
    envelope = json.loads(out.getvalue())
    assert envelope["meta"]["exit_code"] == 2
    assert envelope["error"]["code"] == "ARG_ERROR"
    # The context is depth 0, as json_safe counts: 32 lists, then the cut
    assert envelope["error"]["context"] == {"deep": nested(32, "...")}


class DeepResult:
    """An exec_fallback answering with data nested past the depth limit"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        return {"tree": nested(40, "leaf")}


def test_deep_exec_fallback_data_is_written_whole() -> None:
    """The cut is for error context, as json_safe's is: a command's data is never cut"""
    out = io.StringIO()
    app = App("bean", version="1.0.0", exec_fallback=DeepResult())
    app.run(
        ["exec"],
        stdin=io.StringIO(json.dumps({"_cmd": "old"}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert json.loads(out.getvalue())["data"] == {"tree": nested(40, "leaf")}


@dataclass(frozen=True, slots=True)
class Revoked:
    """A record refusing with data nested past the depth limit"""

    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("revoked", code="TOKEN_REVOKED", data={"tree": nested(40, "leaf")})


def test_a_deep_exits_data_from_a_record_with_a_secret_is_written_whole() -> None:
    """A record's Exit data is redacted of its secret fields, never cut: it is no context"""
    app = App("bean", version="1.0.0")

    @app.command("count", description="Count", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Revoked)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    out = io.StringIO()
    app.run(
        ["count"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": WORD}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert json.loads(out.getvalue())["data"] == {"tree": nested(40, "leaf")}


@dataclass(frozen=True, slots=True)
class TooDeep:
    """A record refusing with data nested past what treaty writes"""

    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("x", code="REVOKED", data={"tree": nested(LEVELS, self.api_token)})


def too_deep_app() -> App:
    app = App("bean", version="1.0.0")

    @app.command("count", description="Count", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=TooDeep)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("echo", description="Echo", danger_level="safe",
                 exit_codes=(), stdin_records=TooDeep)  # fmt: skip
    def echo(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            list(ctx.stdin_records)
        except CliExit as exc:
            assert isinstance(exc.data, dict)
            return exc.data
        return {}

    return app


def run_too_deep(name: str) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    unrecursed(
        lambda: too_deep_app().run(
            [name],
            stdin=io.StringIO(json.dumps({"user": "ann", "api_token": WORD}) + "\n"),
            stdout=out,
            stderr=err,
            env={},
            isatty=False,
        )
    )
    return out.getvalue(), err.getvalue()


def test_a_records_exit_data_too_deep_to_write_is_refused_not_a_crash() -> None:
    """Redacting it stops where treaty stops writing; serializing it refuses it (#691)"""
    for name, code in (("count", "INVALID_EXIT"), ("echo", "INVALID_OUTPUT")):
        stdout, stderr = run_too_deep(name)
        written = stdout + stderr
        assert WORD not in written and "HANDLER_CRASHED" not in written, name
        envelope = json.loads(stdout.splitlines()[-1])
        assert envelope["error"]["code"] == code, (name, envelope["error"])
        assert "nested more than" in envelope["error"]["message"], name


def test_the_uncut_redaction_stops_where_treaty_stops_writing() -> None:
    """With ``cut`` off, redacted walks down to 400 levels, the most treaty writes, under
    the recursion limit, and leaves the part below it as it is (#691)"""
    deep = nested(LEVELS, WORD)
    walked = unrecursed(lambda: redacted(deep, redact, cut=False))
    below, left = deep, walked
    for _ in range(400):
        assert isinstance(below, list) and isinstance(left, list) and left is not below
        below, left = below[0], left[0]
    assert left is below
    # Objects within the limit, the innermost at depth 399, are walked to the bottom
    keyed: object = {"note": WORD}
    for _ in range(399):
        keyed = {"k": keyed}
    inner = unrecursed(lambda: redacted(keyed, redact, cut=False))
    for _ in range(399):
        assert isinstance(inner, dict)
        inner = inner["k"]
    assert inner == {"note": "[REDACTED]"}


def cuts(walk: Callable[[object], object]) -> None:
    deep = {"deep": nested(LEVELS, WORD)}
    assert unrecursed(lambda: walk(deep)) == {"deep": nested(32, "...")}
    assert walk(nested(32, WORD)) == nested(32, "[REDACTED]")
    # The root is depth 0, so its 33rd list is at the limit, and only its item is cut
    assert walk(nested(33, WORD)) == nested(33, "...")


def test_the_walks_cut_past_the_depth_limit_and_keep_what_is_within_it() -> None:
    cuts(lambda v: scrub("", v, redact))
    cuts(lambda v: redacted(v, redact))
    deep = {"deep": nested(LEVELS, WORD)}
    assert unrecursed(lambda: scrub_fields(deep, redact)) == {"deep": nested(32, "...")}
    # A field is depth 1, under its mapping
    assert scrub_fields({"within": nested(31, WORD)}, redact) == {
        "within": nested(31, "[REDACTED]")
    }


def test_the_uncut_scrub_stops_where_treaty_stops_writing() -> None:
    """With ``cut`` off, scrub walks down to ``MAX_OUTPUT_DEPTH`` under the recursion
    limit, and leaves the part below it, which treaty never writes, as it is (#690)"""
    deep = nested(LEVELS, WORD)
    walked = unrecursed(lambda: scrub("", deep, redact, cut=False))
    below, left = deep, walked
    for _ in range(MAX_OUTPUT_DEPTH):
        assert isinstance(below, list) and isinstance(left, list) and left is not below
        below, left = below[0], left[0]
    assert left is below
    fields = unrecursed(lambda: scrub_fields({"deep": deep}, redact, cut=False))
    assert isinstance(fields, dict) and fields.keys() == {"deep"}
    # Objects within the limit, the innermost at depth 399, are walked to the bottom
    keyed: object = {"password": "plain", "note": WORD}
    for _ in range(MAX_OUTPUT_DEPTH - 1):
        keyed = {"k": keyed}
    inner = unrecursed(lambda: scrub("", keyed, redact, cut=False))
    for _ in range(MAX_OUTPUT_DEPTH - 1):
        assert isinstance(inner, dict)
        inner = inner["k"]
    assert inner == {"password": "[REDACTED]", "note": "[REDACTED]"}


def test_a_log_field_is_cut_where_json_safe_cuts_it_not_a_level_sooner() -> None:
    """json_safe already cut each ctx.log field from its own root; the scrub after it
    counts the field as depth 1 and would cut it once more, a level shallower"""
    app = App("bean", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        ctx.log("deep", within=nested(32, WORD), past=nested(40, "leaf"))
        return {"n": 1}

    err = io.StringIO()
    app.run(
        ["go", "--format", "json", "--verbose"],
        stdout=io.StringIO(),
        stderr=err,
        env={"BEAN_AUDIT_LOG": "0"},
        isatty=False,
    )
    (line,) = [json.loads(x) for x in err.getvalue().splitlines() if '"deep"' in x]
    assert line["fields"] == {"within": nested(32, WORD), "past": nested(33, "...")}


def test_audit_log_writes_a_deep_stored_entry_whole(tmp_path: Path) -> None:
    """An entry read back from the log is the command's data, which is never cut"""
    log = tmp_path / "audit.jsonl"
    entry = {"timestamp": "2026-12-30T00:00:00Z", "command": "x", "exit_code": 0,
             "parameters": {"tree": nested(40, "leaf"), "api_token": "[REDACTED]"}}  # fmt: skip
    log.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    out = io.StringIO()
    App("bean", version="1.0.0").run(
        ["audit-log", "--format", "json"],
        stdout=out,
        stderr=io.StringIO(),
        env={"BEAN_AUDIT_LOG": str(log)},
        isatty=False,
    )
    first = json.loads(out.getvalue().splitlines()[0])
    assert first["parameters"] == {"tree": nested(40, "leaf"), "api_token": "[REDACTED]"}
