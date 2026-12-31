"""A secret held in a container other than a list, tuple, set, dict or dataclass is walked
too (#767): a ``deque`` or a ``MappingProxyType`` counted as one leaf, so a secret
whose ``parse=`` put the shared chain ``x1 = [x0, x0]``, ..., ``x32 = [x31, x31]`` in one
was judged small and spelled by its whole text, reaching ``x0`` 2**32 times: the run
hung. Every mapping and every other collection whose text holds its items is now walked,
each container once, and a text, binary or range value stays one leaf."""

import json
import subprocess
import sys
from collections import deque
from collections.abc import Collection, Iterator
from types import MappingProxyType

from treaty._scalars import ScalarRegistry
from treaty._schema import secret_leaves

TEXT = "sk_live_abcdef"
LEAF = TEXT.upper()
"""The chain's leaf: not the text given, which is redacted as the text read anyway"""

APP = """
import io, json, sys
from collections import deque
from dataclasses import dataclass
from types import MappingProxyType
from treaty import App, Ctx, Flag

@dataclass(frozen=True, slots=True)
class Tree:
    value: object

def grow(text: str) -> Tree:
    chain = [text.upper()]
    for _ in range(32):
        chain = [chain, chain]
    held = deque([chain]) if sys.argv[1] == "deque" else MappingProxyType({"k": chain})
    return Tree(held)

app = App("probe", version="1.0.0")
app.scalar(Tree, parse=grow)

@dataclass(frozen=True, slots=True)
class TreeArgs:
    tree: Tree = Flag(default=Tree("unset"), description="A tree", secret=True)

@app.command("grow", description="Grow", danger_level="safe", exit_codes=())
def run(args: TreeArgs, ctx: Ctx) -> dict[str, bool]:
    ctx.warn("SEEN", "saw " + sys.argv[2])
    return {"ok": True}

out, err = io.StringIO(), io.StringIO()
code = app.run(["grow", "--tree-from-env", "TREE", "--format", "json"],
               stdin=io.StringIO(), stdout=out, stderr=err,
               env={"PROBE_AUDIT_LOG": "0", "TREE": sys.argv[3]}, isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def _warned(holder: str) -> str:
    """The app run in a child, so a hang fails the test at its timeout"""
    done = subprocess.run(
        [sys.executable, "-c", APP, holder, LEAF, TEXT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    code, out, err = json.loads(done.stdout)
    assert code == 0, (out, err)
    assert LEAF not in out and LEAF not in err
    warnings = json.loads(out)["warnings"]
    assert [w["code"] for w in warnings] == ["SEEN"]
    return str(warnings[0]["message"])


def test_a_secret_deque_of_a_shared_chain_runs_and_its_leaf_is_redacted() -> None:
    assert _warned("deque") == "saw [REDACTED]"


def test_a_secret_mappingproxy_of_a_shared_chain_runs_and_its_leaf_is_redacted() -> None:
    assert _warned("mappingproxy") == "saw [REDACTED]"


def test_secret_leaves_walks_a_deque_and_a_mappingproxy() -> None:
    scalars = ScalarRegistry()
    leaves, whole = secret_leaves(deque([LEAF, "other-leaf"]), scalars)
    assert sorted(leaves) == sorted([LEAF, "other-leaf"])
    assert whole
    leaves, whole = secret_leaves(MappingProxyType({"key": LEAF}), scalars)
    assert sorted(leaves) == sorted(["key", LEAF])
    assert whole


def test_secret_leaves_keeps_text_binary_and_range_values_whole() -> None:
    scalars = ScalarRegistry()

    class Token(str):
        pass

    assert secret_leaves(Token(LEAF), scalars) == ([LEAF], True)
    assert secret_leaves(b"abc", scalars) == (["b'abc'"], True)
    assert secret_leaves(bytearray(b"abc"), scalars) == (["bytearray(b'abc')"], True)
    # A range's text is its bounds, not its items: never walked item by item
    assert secret_leaves(range(10**12), scalars) == (["range(0, 1000000000000)"], True)


class _Unreadable(Collection[str]):
    """A collection whose items can't be read: its __iter__ is user code that raises"""

    def __len__(self) -> int:
        return 1

    def __iter__(self) -> Iterator[str]:
        raise RuntimeError("no items")

    def __contains__(self, item: object) -> bool:
        return False

    def __str__(self) -> str:
        return "Unreadable(" + LEAF + ")"


def test_secret_leaves_spells_a_collection_whose_items_raise_by_its_text() -> None:
    # Reading the items is user code: its error is neither raised nor lets the value
    # through, which is spelled by its text, as before #767
    assert secret_leaves(_Unreadable(), ScalarRegistry()) == ([f"Unreadable({LEAF})"], True)
