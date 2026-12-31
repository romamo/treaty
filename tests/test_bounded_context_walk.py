"""An error context of containers shared many times over is written at once (#598): a
chain ``x1 = [x0, x0]``, ..., ``x31 = [x30, x30]`` holds no cycle, so neither the depth
cut nor the cycle cut stopped a walk from reaching ``x0`` 2**32 times, and the run hung.
Each walk now spends a fixed budget of nodes and writes what is past it as ``...``;
``holds_external`` walks a container again only when it meets it nearer the top."""

import json
import subprocess
import sys
from pathlib import Path

from treaty import External
from treaty._envelope import NodeBudget, json_safe
from treaty._out import holds_external
from treaty._redact import redacted
from treaty._scalars import ScalarRegistry
from treaty._schema import to_jsonable

WORD = "sk_live_abcdef"

APP = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Exit, External, Flag

@dataclass(frozen=True, slots=True)
class WordArgs:
    word: str = Flag(default="", secret=True, description="A string secret")

app = App("probe", version="1.0.0")

@app.command("fail", description="Fail", danger_level="safe", exit_codes=())
def fail(args: WordArgs, ctx: Ctx) -> dict[str, bool]:
    chain = [args.word]
    for _ in range(28):  # the secret stays within json_safe's depth limit
        chain = [chain, chain]
    context = {"chain": chain}
    if sys.argv[1] == "external":
        context["output"] = [External("child output")]
    raise Exit.ARG_ERROR("bad", context=context)

out = io.StringIO()
app.run(["fail", "--word-from-env", "PROBE_WORD"], stdin=io.StringIO(), stdout=out,
        stderr=io.StringIO(), env={"PROBE_WORD": sys.argv[2]}, isatty=False)
print(out.getvalue())
"""

DECLARED = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Exit, Flag

@dataclass(frozen=True, slots=True)
class WordArgs:
    word: str = Flag(default="", secret=True, description="A string secret")

app = App("probe", version="1.0.0")

@app.command("find", description="Find", danger_level="safe", exit_codes=("NOT_FOUND",))
def find(args: WordArgs, ctx: Ctx) -> dict[str, bool]:
    chain = [args.word]
    for _ in range(32):  # the secret at each level, so one is in reach of the depth limit
        chain = [args.word, chain, chain]
    raise Exit.NOT_FOUND("bad", context={"chain": chain})

out = io.StringIO()
code = app.run(["find", "--word-from-env", "PROBE_WORD"], stdin=io.StringIO(), stdout=out,
               stderr=io.StringIO(), env={"PROBE_WORD": sys.argv[1]}, isatty=False)
print(json.dumps([code, out.getvalue()]))
"""

WALKS = """
import json, sys
from treaty._redact import redacted, scrub, scrub_fields

word = sys.argv[1]
chain = [word]
for _ in range(28):  # the secret stays within the walks' depth limit (#584)
    chain = [chain, chain]
redact = lambda text: text.replace(word, "[REDACTED]")
print(json.dumps([
    redacted({"chain": chain}, redact),
    scrub("", chain, redact),
    scrub_fields({"chain": chain}, redact),
]))
"""


COMBINED = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Flag, ParseError

@dataclass(frozen=True, slots=True)
class Args:
    layout: str = Flag(default="json", description="Format")

    def __post_init__(self) -> None:
        raise ParseError.combine(
            [ParseError(f"e{i}", context={"v": list(range(6000))}) for i in range(3)]
        )

app = App("probe", version="1.0.0")

@app.command("get", description="Get", danger_level="safe", exit_codes=())
def get(args: Args, ctx: Ctx) -> dict[str, bool]:
    return {}

out, err = io.StringIO(), io.StringIO()
code = app.run(["get", "--format", sys.argv[1]], stdin=io.StringIO(), stdout=out,
               stderr=err, env={}, isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def _run(code: str, *argv: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", code, *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_shared_chain_in_a_handler_arg_error_writes_the_envelope_with_no_secret() -> None:
    out = _run(APP, "plain", WORD)
    assert WORD not in out
    error = json.loads(out)["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    shown = json.dumps(error["context"])
    assert "[REDACTED]" in shown
    assert '"..."' in shown


def test_an_external_beside_a_shared_chain_in_a_handler_arg_error_is_found() -> None:
    error = json.loads(_run(APP, "external", WORD))["error"]
    assert error["code"] == "INVALID_EXIT"
    assert "treaty.External" in str(error["message"])


def test_a_shared_chain_in_a_declared_exit_writes_the_envelope_with_no_secret() -> None:
    code, out = json.loads(_run(DECLARED, WORD))
    assert WORD not in out
    assert code == 5
    envelope = json.loads(out)
    assert envelope["meta"]["exit_code"] == 5
    assert envelope["error"]["code"] == "NOT_FOUND"
    shown = json.dumps(envelope["error"]["context"])
    assert "[REDACTED]" in shown
    assert '"..."' in shown


def test_the_redaction_walks_cut_a_shared_chain_and_let_no_secret_through() -> None:
    out = _run(WALKS, WORD)
    assert WORD not in out
    for shown in json.loads(out):
        assert "[REDACTED]" in json.dumps(shown)
        assert '"..."' in json.dumps(shown)


def _combined_envelope(form: str) -> dict[str, object]:
    code, out, err = json.loads(_run(COMBINED, form))
    assert code == 2, err
    text = out if form == "json" else err.splitlines()[-1]
    envelope = json.loads(text)
    assert isinstance(envelope, dict)
    return envelope


def test_a_combined_error_past_the_budget_keeps_each_entry_a_mapping() -> None:
    # The items share one budget: once it runs out, an entry's values are cut to "...",
    # never the entry itself, so the envelope is written (#744)
    for form in ("json", "ndjson"):
        error = _combined_envelope(form)["error"]
        assert isinstance(error, dict)
        assert error["code"] == "ARG_ERROR"
        first, second, third = error["errors"]
        assert first["message"] == "e0"
        assert first["context"] == {"v": list(range(6000))}
        assert second["message"] == "e1"
        assert second["context"]["v"][0] == 0
        assert second["context"]["v"][-1] == "..."
        assert third == {"message": "...", "context": "..."}


def test_a_combined_error_past_the_budget_writes_its_plain_lines() -> None:
    code, out, err = json.loads(_run(COMBINED, "plain"))
    assert code == 2, err
    assert "Validation failed: 3 errors" in err
    assert "- e0" in err
    assert "- ..." in err


def _chain(levels: int) -> list[object]:
    chain: list[object] = [1]
    for _ in range(levels):
        chain = [chain, chain]
    return chain


def _expanded(levels: int) -> list[object]:
    return [1] if levels == 0 else [_expanded(levels - 1), _expanded(levels - 1)]


def test_a_shared_chain_under_the_budget_is_written_in_full() -> None:
    assert json_safe({"chain": _chain(8)}) == {"chain": _expanded(8)}
    flat = list(range(5000))
    assert json_safe({"flat": flat}) == {"flat": flat}


def test_a_budgeted_conversion_writes_what_redacted_wrote_unbudgeted() -> None:
    # The declared exit converts a context with a budget before it redacts it: the
    # budget cuts no item that redacted kept, under the budget or past it
    def redact(text: str) -> str:
        return text.replace(WORD, "[REDACTED]")

    for context in (
        {"chain": _chain(8)},
        {"chain": _chain(14), "word": WORD},
        {"flat": [WORD, *range(12_000)]},
        {"blobs": [b"\x00\xff"] * 6_000, "after": [WORD] * 10},
    ):
        whole = to_jsonable(context, ScalarRegistry(), base=Path("/"))
        cut = to_jsonable(context, ScalarRegistry(), base=Path("/"), budget=NodeBudget())
        assert redacted(cut, redact) == redacted(whole, redact)


def test_holds_external_finds_one_shared_or_met_deep_before_it_is_met_near_the_top() -> None:
    bottom: list[object] = [External("x")]
    chain: list[object] = bottom
    for _ in range(20):
        chain = [chain, chain]
    assert holds_external({"chain": chain})
    # ``box`` is first met past the depth limit's reach of its External, then near the
    # top: the second meeting walks it again and finds it
    box: list[object] = [External("x")]
    for _ in range(6):
        box = [box]
    deep: list[object] = box
    for _ in range(60):
        deep = [deep]
    assert not holds_external({"deep": deep})
    assert holds_external({"deep": deep, "box": box})
    assert not holds_external({"chain": _chain(20)})
