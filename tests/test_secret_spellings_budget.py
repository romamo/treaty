"""A secret value or an effective setting of containers shared many times over is
handled at once (#665): a scalar's ``parse=`` that builds ``x1 = [x0, x0]``, ...,
``x32 = [x31, x31]`` holds no cycle, yet building the redactor took ``str``, ``repr`` and
the JSON form of a secret argument or setting with no node budget, and resolving the
settings converted every effective setting with none, reaching ``x0`` 2**32 times: the
run hung. The redactor now takes the spellings of each leaf of such a secret, walking
each container once, and the effective settings are converted with a node budget."""

import json
import subprocess
import sys

from treaty._envelope import MAX_NODES
from treaty._scalars import ScalarRegistry
from treaty._schema import secret_leaves

TEXT = "sk_live_abcdef"
LEAF = TEXT.upper()
"""The chain's leaf: not the text given, which is redacted as the text read anyway"""

APP = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Flag

@dataclass(frozen=True, slots=True)
class Tree:
    value: object

def grow(text: str) -> Tree:
    chain = [text.upper()]
    for _ in range(int(sys.argv[2])):
        chain = [chain, chain]
    return Tree(chain)

@dataclass(frozen=True)
class Settings:
    vault: Tree = Flag(default=Tree("unset"), description="A vault", secret=True)
    shape: Tree = Flag(default=Tree("unset"), description="A shape")

app = App("probe", version="1.0.0", settings=Settings)
app.scalar(Tree, parse=grow)

@dataclass(frozen=True, slots=True)
class TreeArgs:
    tree: Tree = Flag(default=Tree("unset"), description="A tree", secret=True)

@app.command("grow", description="Grow", danger_level="safe", exit_codes=())
def run(args: TreeArgs, ctx: Ctx, settings: Settings) -> dict[str, bool]:
    ctx.warn("SEEN", "saw " + sys.argv[3])
    return {"ok": True}

out, err = io.StringIO(), io.StringIO()
code = app.run([*sys.argv[4:]], stdin=io.StringIO(), stdout=out, stderr=err,
               env=json.loads(sys.argv[1]), isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def _run(env: dict[str, str], levels: int, said: str, *argv: str) -> tuple[int, str, str]:
    """The app run in a child, so a hang fails the test at its timeout"""
    done = subprocess.run(
        [sys.executable, "-c", APP, json.dumps({"PROBE_AUDIT_LOG": "0", **env}), str(levels)]
        + [said, *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    code, out, err = json.loads(done.stdout)
    assert code == 0, (out, err)
    return code, out, err


def _warned(env: dict[str, str], levels: int, said: str, *argv: str) -> str:
    _, out, err = _run(env, levels, said, "grow", *argv, "--format", "json")
    assert LEAF not in out and LEAF not in err
    warnings = json.loads(out)["warnings"]
    assert [w["code"] for w in warnings] == ["SEEN"]
    return str(warnings[0]["message"])


def test_a_secret_argument_of_a_shared_chain_runs_and_its_leaf_is_redacted() -> None:
    said = _warned({"TREE": TEXT}, 32, LEAF, "--tree-from-env", "TREE")
    assert said == "saw [REDACTED]"


def test_a_secret_setting_of_a_shared_chain_runs_and_its_leaf_is_redacted() -> None:
    assert _warned({"PROBE_VAULT": TEXT}, 32, LEAF) == "saw [REDACTED]"


def test_a_small_secret_of_a_shared_chain_is_redacted_whole_as_before() -> None:
    # Small enough to convert: its str and repr are spellings, as before
    whole = f"Tree(value={[[LEAF], [LEAF]]!r})"
    said = _warned({"TREE": TEXT}, 1, whole, "--tree-from-env", "TREE")
    assert said == "saw [REDACTED]"


def _shown(levels: int) -> object:
    argv = ("grow", "--show-config", "--format", "json")
    _, out, _ = _run({"PROBE_SHAPE": "plain-leaf"}, levels, "nothing", *argv)
    assert len(out) < 1_000_000
    shown = json.loads(out)["data"]["effective_config"]
    assert shown["vault"] == "[REDACTED]"
    return shown["shape"]


def test_an_effective_setting_of_a_shared_chain_is_written_cut() -> None:
    # The first half spends the budget: the second is the cut marker
    shape = _shown(32)
    assert isinstance(shape, list)
    assert len(shape) == 2
    assert isinstance(shape[0], list)
    assert shape[1] == "..."


def test_a_small_effective_setting_is_written_in_full() -> None:
    assert _shown(1) == [["PLAIN-LEAF"], ["PLAIN-LEAF"]]


REFUSED = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Flag

@dataclass(frozen=True, slots=True)
class Tree:
    value: object

def grow(text: str) -> Tree:
    chain = [text.upper()]
    for _ in range(int(sys.argv[1])):
        chain = [chain, chain]
    return Tree(chain)

@dataclass(frozen=True)
class Settings:
    vault: Tree = Flag(default=Tree("unset"), description="A vault", secret=True)

    def __post_init__(self) -> None:
        raise ValueError("refused " + sys.argv[2])

app = App("probe", version="1.0.0", settings=Settings)
app.scalar(Tree, parse=grow)

@dataclass(frozen=True)
class NoArgs:
    pass

@app.command("go", description="Go", danger_level="safe", exit_codes=())
def run(args: NoArgs, ctx: Ctx, settings: Settings) -> dict[str, bool]:
    return {"ok": True}

out, err = io.StringIO(), io.StringIO()
code = app.run(["go", "--format", "json"], stdin=io.StringIO(), stdout=out, stderr=err,
               env={"PROBE_AUDIT_LOG": "0", "PROBE_VAULT": sys.argv[3]}, isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def test_a_refused_secret_setting_of_a_shared_chain_is_redacted_by_its_leaves() -> None:
    # Settings a __post_init__ refuses: their error message is redacted too, and
    # spelling the secret there must not expand the chain either
    done = subprocess.run(
        [sys.executable, "-c", REFUSED, "32", LEAF, TEXT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    code, out, err = json.loads(done.stdout)
    assert code != 0
    assert LEAF not in out and LEAF not in err
    assert "refused [REDACTED]" in json.loads(out)["error"]["message"]


def test_secret_leaves_walks_each_container_once_and_judges_the_whole_size() -> None:
    chain: object = [LEAF]
    for _ in range(32):
        chain = [chain, chain]
    assert secret_leaves(chain, ScalarRegistry()) == ([LEAF], False)
    # Booleans and None are no secret; a number is spelled by its text
    small = {"a": [1, 2.5, True, None], "b": (LEAF,)}
    leaves, whole = secret_leaves(small, ScalarRegistry())
    assert sorted(leaves) == sorted(["a", "b", "1", "2.5", LEAF])
    assert whole
    # Just past the budget, or holding itself: leaves only
    assert not secret_leaves(list(range(MAX_NODES)), ScalarRegistry())[1]
    assert secret_leaves(list(range(MAX_NODES - 1)), ScalarRegistry())[1]
    cyclic: list[object] = [LEAF]
    cyclic.append(cyclic)
    assert secret_leaves(cyclic, ScalarRegistry()) == ([LEAF], False)
