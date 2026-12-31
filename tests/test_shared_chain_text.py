"""A value treaty makes text of is written at once however often it shares a part (#693):
``str()`` of a dataclass chain ``x1 = D(x0, x0)``, ..., ``x31 = D(x30, x30)``, or of a
tuple chain ``k1 = (k0, k0)``, ..., spells ``x0`` 2**31 times, and the run hung with no
envelope. The text of a tuple, or of a dataclass whose ``__repr__`` ``dataclasses`` wrote,
is built under a node budget: as ``str()`` writes it when it fits, else cut with ``...``."""

import json
import subprocess
import sys
from dataclasses import dataclass, field

from treaty._envelope import CUT, UNPRINTABLE, json_safe, printed
from treaty._redact import redacted

WORD = "sk_live_abcdef"

APP = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, Exit, Flag

@dataclass(frozen=True, slots=True)
class WordArgs:
    word: str = Flag(default="", secret=True, description="A string secret")

@dataclass(frozen=True)
class Node:
    left: object
    right: object

app = App("probe", version="1.0.0")

@app.command("fail", description="Fail", danger_level="safe", exit_codes=())
def fail(args: WordArgs, ctx: Ctx) -> dict[str, bool]:
    node = key = args.word
    for _ in range(31):
        node = Node(node, node)
        key = (key, key)
    context = {"node": node} if sys.argv[1] == "value" else {key: 1}
    raise Exit.ARG_ERROR("bad", context=context)

out = io.StringIO()
code = app.run(["fail", "--word-from-env", "PROBE_WORD"], stdin=io.StringIO(), stdout=out,
               stderr=io.StringIO(), env={"PROBE_WORD": sys.argv[2]}, isatty=False)
print(json.dumps([code, out.getvalue()]))
"""

TEXTS = """
import json
from dataclasses import dataclass
from treaty._envelope import json_safe, printed
from treaty._redact import redacted

@dataclass
class Node:
    left: object
    right: object

node = key = "x"
for _ in range(31):
    node = Node(node, node)
    key = (key, key)
kept = redacted({key: 1}, lambda text: text.replace("x", "y"))
print(json.dumps([printed(node), printed(key), json_safe({key: 1}), kept]))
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


def test_a_dataclass_chain_in_an_exit_context_writes_the_envelope_with_no_secret() -> None:
    code, out = json.loads(_run(APP, "value", WORD))
    assert WORD not in out
    error = json.loads(out)["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    assert code == json.loads(out)["meta"]["exit_code"]
    shown = error["context"]["node"]
    assert shown.startswith("Node(left=Node(left=")
    assert "[REDACTED]" in shown
    assert shown.endswith(CUT)


def test_a_tuple_chain_key_in_an_exit_context_writes_the_envelope_with_no_secret() -> None:
    code, out = json.loads(_run(APP, "key", WORD))
    assert WORD not in out
    error = json.loads(out)["error"]
    assert error["code"] == "VALIDATION_AFTER_START"
    assert code == json.loads(out)["meta"]["exit_code"]
    [shown] = error["context"]
    assert shown.startswith("((((")
    assert "[REDACTED]" in shown
    assert shown.endswith(CUT)


def test_the_text_of_a_shared_chain_is_cut() -> None:
    node, key, safe, kept = json.loads(_run(TEXTS))
    for text in (node, key, *safe, *kept):
        assert text.endswith(CUT)
        assert len(text) < 200_000


@dataclass
class Pair:
    left: object
    right: object = field(default=None)
    hidden: object = field(default=None, repr=False)


@dataclass
class Own(Pair):
    def __repr__(self) -> str:
        return "own"


@dataclass(repr=False)
class Bare:
    value: object


@dataclass
class Shown:
    value: object

    def __str__(self) -> str:
        return "shown"


@dataclass
class Raises:
    value: object

    def __repr__(self) -> str:
        raise ValueError("no")


class Sub(Pair):
    pass


@dataclass(repr=False)
class More(Pair):
    extra: object = 1


@dataclass(frozen=True, slots=True)
class Leaf:
    value: object


def test_a_small_value_reads_as_str_writes_it() -> None:
    loop = Pair("a")
    loop.right = loop
    listed: list[object] = []
    listed.append(listed)
    looped: dict[str, object] = {}
    looped["me"] = looped
    for value in (
        (),
        ("a",),
        ("it's", 'say "hi"', 1, 1.5, None, True),
        ((1, 2), (3,), [4, {"k": (5,)}], {6}, frozenset({7}), set(), frozenset()),
        Pair("a", (1, Pair(b"x", [Pair(2)]))),
        Pair(Own(1), Bare(2)),
        Sub("a", Sub("b")),
        More("a", Leaf("b")),
        loop,
        (listed, looped, Pair(listed)),
        (Shown(1),),
    ):
        assert printed(value) == str(value)
    assert printed(Shown(1)) == "shown"


def test_a_part_whose_repr_raises_makes_the_whole_unprintable() -> None:
    assert printed((1, Raises(2))) == UNPRINTABLE
    assert printed(Pair(Raises(2))) == UNPRINTABLE


def test_a_small_tuple_key_reads_as_str_writes_it() -> None:
    key = ("a", (1, Leaf("b")))
    assert json_safe({key: 1}) == {str(key): 1}
    assert redacted({key: 1}, lambda text: text.replace("b", "B")) == {
        str(key).replace("b", "B"): 1
    }
    assert redacted({key: 1}, str) == {key: 1}


def test_a_list_chain_in_a_dataclass_is_cut_and_a_deep_one_is_unprintable() -> None:
    chain: list[object] = [WORD]
    for _ in range(31):
        chain = [chain, chain]
    text = printed(Pair(chain))
    assert text.startswith("Pair(left=[[[") and text.endswith(CUT)
    deep: object = 0
    for _ in range(sys.getrecursionlimit() + 1):
        deep = (deep,)
    assert printed(deep) == UNPRINTABLE
