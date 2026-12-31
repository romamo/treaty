"""An audit entry's arguments of containers shared many times over are written at once
(#613): a scalar's ``parse=`` that builds ``x1 = [x0, x0]``, ..., ``x32 = [x31, x31]``
holds no cycle, yet the audit converted it with no node budget before ``scrub`` cut it,
reaching ``x0`` 2**32 times, and the run hung. The conversion now spends the budget
``scrub`` spends, by the same rule: a value under a secret-named key is masked, never
walked or counted, so what ``scrub`` writes in full is still written in full."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from treaty._redact import scrub
from treaty._scalars import ScalarRegistry
from treaty._schema import audit_jsonable, to_jsonable

WORD = "sk_live_abcdef"

APP = """
import io, json, sys
from dataclasses import dataclass
from pathlib import Path
from treaty import App, Arg, AuditLog, Ctx

@dataclass(frozen=True, slots=True)
class Tree:
    value: object

def grow(text: str) -> Tree:
    chain = ["leaf"]
    for _ in range(32):
        chain = [chain, chain]
    secret = {"text": text, "more": chain}
    if sys.argv[3] == "masked":  # the shared chain only under a secret-named key
        return Tree({"password": secret, "after": "kept"})
    return Tree({"chain": chain, "password": secret, "after": "kept"})

app = App("probe", version="1.0.0", audit_log=AuditLog(path=Path(sys.argv[1])))
app.scalar(Tree, parse=grow)

@dataclass(frozen=True, slots=True)
class TreeArgs:
    tree: Tree = Arg(description="A tree")
    label: str = Arg(description="A label")

@app.command("grow", description="Grow", danger_level="safe", exit_codes=())
def run(args: TreeArgs, ctx: Ctx) -> dict[str, bool]:
    return {"ok": True}

out, err = io.StringIO(), io.StringIO()
code = app.run([*sys.argv[4:], "grow", sys.argv[2], "plain"], stdin=io.StringIO(),
               stdout=out, stderr=err, env={}, isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def _run(*argv: str) -> list[object]:
    done = subprocess.run(
        [sys.executable, "-c", APP, *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert WORD not in done.stdout
    assert WORD not in done.stderr
    return list(json.loads(done.stdout))


def _entries(tmp_path: Path, mode: str) -> list[dict[str, Any]]:
    log = tmp_path / f"{mode}.jsonl"
    for verbosity in ((), ("-v",), ("-vv",), ("--quiet",)):
        code, out, err = _run(str(log), WORD, mode, *verbosity)
        assert code == 0, (verbosity, out, err)
    text = log.read_text(encoding="utf-8")
    assert WORD not in text
    entries = [json.loads(line) for line in text.splitlines()]
    assert len(entries) == 4
    for entry in entries:
        assert entry["args"]["label"] == "plain"
    return entries


def test_a_shared_chain_in_an_argument_writes_a_bounded_audit_entry_with_no_secret(
    tmp_path: Path,
) -> None:
    # The budgeted chain is still longer than an entry: the line is cut to its size
    for entry in _entries(tmp_path, "chain"):
        assert entry["args"]["tree"] == "[TRUNCATED]"
        assert entry["truncated"] is True


def test_a_shared_chain_under_a_secret_key_is_masked_unwalked_and_costs_nothing(
    tmp_path: Path,
) -> None:
    for entry in _entries(tmp_path, "masked"):
        assert entry["args"]["tree"] == {"password": "[REDACTED]", "after": "kept"}


def _audited(value: object) -> object:
    return scrub("tree", audit_jsonable("tree", value, ScalarRegistry(), base=Path("/")))


def _scrubbed(value: object) -> object:
    return scrub("tree", to_jsonable(value, ScalarRegistry(), base=Path("/")))


class _PrintedSecret(str):
    """A key scrub reads by its str, which names a secret though its text does not"""

    __slots__ = ()

    def __str__(self) -> str:
        return "password"


def _nested(value: object, depth: int) -> object:
    for _ in range(depth):
        value = [value]
    return value


def test_the_budgeted_conversion_cuts_nothing_scrub_wrote_in_full() -> None:
    # A secret-keyed subtree past the budget costs nothing, as in scrub: the value after
    # it is still written, and an argument tree under the budget is written as before
    for value in (
        {"password": list(range(20_000)), "after": "kept"},
        {"nested": {"api_token": [[1] * 50] * 400}, "after": list(range(9_000))},
        {"plain": list(range(5_000)), "deep": {"a": {"b": [1, 2, {"c": None}]}}},
        {"flat": list(range(12_000))},
        [{"secret": WORD}, *range(11_000)],
        {"deep": _nested(list(range(20_000)), 34), "after": "kept"},
        {_PrintedSecret("x"): list(range(20_000)), "after": "kept"},
    ):
        assert _audited(value) == _scrubbed(value)
    kept = _audited({"password": list(range(20_000)), "after": "kept"})
    assert kept == {"password": "[REDACTED]", "after": "kept"}
