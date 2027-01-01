"""An error context of containers shared many times over is written at once (#598): a
chain ``x1 = [x0, x0]``, ..., ``x31 = [x30, x30]`` holds no cycle, so neither the depth
cut nor the cycle cut stopped a walk from reaching ``x0`` 2**32 times, and the run hung.
Each walk now spends a fixed budget of nodes and writes what is past it as ``...``;
``holds_external`` walks a container again only when it meets it nearer the top."""

import json
import subprocess
import sys
from enum import Enum
from pathlib import Path

import pytest

from treaty import External
from treaty._envelope import NodeBudget, json_safe
from treaty._errors import SchemaError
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


LATE_EXTERNAL = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Exit, External

@dataclass(frozen=True, slots=True)
class Box:
    inner: object

@dataclass(frozen=True, slots=True)
class NoArgs:
    pass

app = App("probe", version="1.0.0")

@app.command("find", description="Find", danger_level="safe", exit_codes=("NOT_FOUND",))
def find(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
    late = {"list": [External("x")], "box": Box([External("x")])}[sys.argv[1]]
    raise Exit.NOT_FOUND("bad", context={"flat": [*range(12_000), late]})

out = io.StringIO()
code = app.run(["find"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), isatty=False)
print(json.dumps([code, out.getvalue()]))
"""

CHAIN = """
import json
from pathlib import Path
from treaty._envelope import NodeBudget
from treaty._scalars import ScalarRegistry
from treaty._schema import to_jsonable

chain = [1]
for _ in range(31):
    chain = [chain, chain]
print(json.dumps(to_jsonable({"chain": chain}, ScalarRegistry(), base=Path("/"),
                             context=True, budget=NodeBudget())))
"""


def test_an_external_past_the_budget_of_a_declared_exit_is_refused() -> None:
    # The budget writes what is past it as "...", yet an External there is still found,
    # as converting it would have found it (#692)
    for late in ("list", "box"):
        code, out = json.loads(_run(LATE_EXTERNAL, late))
        error = json.loads(out)["error"]
        assert error["code"] == "INVALID_EXIT", late
        assert "treaty.External" in str(error["message"])
        assert code != 5


def test_the_check_past_the_budget_visits_a_shared_chain_once() -> None:
    # 2**31 paths through 32 distinct lists: the check of the cut part is still prompt
    shown = _run(CHAIN)
    assert '"..."' in shown


FRESH = """
import io, json, sys
from dataclasses import dataclass, field
from treaty import App, Ctx, Exit

@dataclass
class Node:
    child: object = field(init=False)

Node.child = property(lambda self: Node())  # a fresh Node on every read, without end

@dataclass
class Wide:
    level: int
    left: object = field(init=False)
    right: object = field(init=False)

# 2**31 fresh Wides, 30 deep: within the depth limit, past any count
Wide.left = property(lambda self: Wide(self.level + 1) if self.level < 30 else None)
Wide.right = property(lambda self: Wide(self.level + 1) if self.level < 30 else None)

@dataclass(frozen=True, slots=True)
class NoArgs:
    pass

app = App("probe", version="1.0.0")

@app.command("find", description="Find", danger_level="safe", exit_codes=("NOT_FOUND",))
def find(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
    late = {"deep": Node(), "wide": Wide(0)}[sys.argv[1]]
    raise Exit.NOT_FOUND("bad", context={"flat": [*range(12_000), late]})

out = io.StringIO()
code = app.run(["find"], stdin=io.StringIO(), stdout=out, stderr=io.StringIO(), isatty=False)
print(json.dumps([code, out.getvalue()]))
"""


def test_the_check_past_the_budget_ends_on_a_field_made_fresh_on_each_read() -> None:
    # Each read makes a new dataclass, so checking each once by id never ends the walk:
    # past the depth limit or the count nothing proves the cut part holds no External,
    # and the exit is refused rather than hanging with no envelope
    for late in ("deep", "wide"):
        code, out = json.loads(_run(FRESH, late))
        error = json.loads(out)["error"]
        assert error["code"] == "INVALID_EXIT", late
        assert "treaty.External" in str(error["message"])
        assert code != 5


def test_the_check_past_the_budget_skips_a_value_whose_type_cannot_be_read() -> None:
    class Unreadable:
        def __getattribute__(self, name: str) -> object:
            raise RuntimeError(name)

    context = {"flat": [*range(12_000), [Unreadable()]]}
    cut = to_jsonable(context, ScalarRegistry(), base=Path("/"), context=True, budget=NodeBudget())
    assert isinstance(cut, dict)
    assert cut["flat"][-1] == "..."


class Spooked(type):
    """A metaclass whose attribute lookup raises: the dataclass check reads the class"""

    def __getattribute__(cls, name: str) -> object:
        raise RuntimeError("spooked")


class Ghost(metaclass=Spooked):
    pass


def test_the_check_past_the_budget_skips_a_value_whose_class_lookup_raises() -> None:
    # Conversion writes it [UNPRINTABLE] (#709); the check of the cut part skips it
    context = {"flat": [*range(12_000), [Ghost()]]}
    cut = to_jsonable(context, ScalarRegistry(), base=Path("/"), context=True, budget=NodeBudget())
    assert isinstance(cut, dict)
    assert cut["flat"][-1] == "..."


class Marked(Enum):
    A = (1, External("x"))


def test_the_check_past_the_budget_reads_an_enum_members_value() -> None:
    # Conversion converts a member's value (#712), so an External there is refused
    # past the budget too
    for where in ([Marked.A], [*range(12_000), [Marked.A]]):
        with pytest.raises(SchemaError, match="treaty.External"):
            to_jsonable(
                {"flat": where}, ScalarRegistry(), base=Path("/"), context=True, budget=NodeBudget()
            )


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
