"""A ``stdin_records=`` record's secret-named field whose scalar ``parse=`` builds containers
shared many times over, ``x1 = [x0, x0]``, ..., ``x32 = [x31, x31]``, is handled at once
(#766): learning its spellings took ``str`` and ``repr`` of the value and of its direct
items with no node budget, reaching ``x0`` 2**32 times, and the run hung. A value within
the budget and free of cycles keeps its whole ``str`` and ``repr`` as spellings; any other
is spelled by its leaves, as a secret argument or setting is (#665)."""

import io
import json
import subprocess
import sys
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, NoArgs

TEXT = "sk_live_abcdef"
LEAF = TEXT.upper()
"""The chain's leaf: not the text given, which is redacted as the text read anyway"""

APP = """
import io, json, sys
from dataclasses import dataclass
from treaty import App, Ctx, NoArgs

@dataclass(frozen=True, slots=True)
class Tree:
    value: object

def grow(text: str) -> Tree:
    levels = int(sys.argv[1])
    if levels < 0:
        cyclic = [text.upper()]
        cyclic.append(cyclic)
        return Tree(cyclic)
    chain = [text.upper()]
    for _ in range(levels):
        chain = [chain, chain]
    return Tree(chain)

@dataclass(frozen=True, slots=True)
class One:
    user: str
    api_token: Tree

@dataclass(frozen=True, slots=True)
class Many:
    user: str
    api_tokens: list[Tree]

app = App("probe", version="1.0.0")
app.scalar(Tree, parse=grow)

@app.command("one", description="One", danger_level="safe", exit_codes=(), stdin_records=One)
def one(args: NoArgs, ctx: Ctx) -> dict[str, int]:
    n = 0
    for record in ctx.stdin_records:
        ctx.warn("SEEN", "saw " + sys.argv[2])
        n += 1
    return {"count": n}

@app.command("many", description="Many", danger_level="safe", exit_codes=(), stdin_records=Many)
def many(args: NoArgs, ctx: Ctx) -> dict[str, int]:
    n = 0
    for record in ctx.stdin_records:
        ctx.warn("SEEN", "saw " + sys.argv[2])
        n += 1
    return {"count": n}

out, err = io.StringIO(), io.StringIO()
code = app.run([sys.argv[3], "--format", "json"], stdin=io.StringIO(sys.argv[4]),
               stdout=out, stderr=err, env={"PROBE_AUDIT_LOG": "0"}, isatty=False)
print(json.dumps([code, out.getvalue(), err.getvalue()]))
"""


def _said(levels: int, said: str, command: str) -> str:
    """The warning the handler wrote quoting ``said``, from the app run in a child, so a
    hang fails the test at its timeout"""
    record = {
        "one": {"user": "ann", "api_token": TEXT},
        "many": {"user": "ann", "api_tokens": [TEXT]},
    }
    done = subprocess.run(
        [sys.executable, "-c", APP, str(levels), said, command, json.dumps(record[command]) + "\n"],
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


@pytest.mark.parametrize("command", ["one", "many"])
def test_a_record_secret_of_a_shared_chain_runs_and_its_leaf_is_redacted(command: str) -> None:
    assert _said(32, LEAF, command) == "saw [REDACTED]"


@pytest.mark.parametrize("command", ["one", "many"])
def test_a_small_record_secret_is_redacted_whole_as_before(command: str) -> None:
    # Within the budget: its whole str and repr are spellings, as before
    whole = f"Tree(value={[[LEAF], [LEAF]]!r})"
    assert _said(1, whole, command) == "saw [REDACTED]"


def test_a_cyclic_record_secret_is_redacted_by_its_leaves() -> None:
    assert _said(-1, LEAF, "one") == "saw [REDACTED]"


class Token:
    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:
        return f"Token({self.text!r})"


def _broken(value: Token) -> str:
    raise RuntimeError("serialize broke")


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: Token


def test_a_record_secret_whose_serialize_raises_is_still_spelled_whole() -> None:
    # Spelling the secret runs no scalar's serialize= the handler never asked for: one that
    # raises leaves the record read and its secret redacted by its whole repr, as before
    app = App("probe", version="1.0.0")
    app.scalar(Token, parse=Token, serialize=_broken)

    @app.command("one", description="One", danger_level="safe", exit_codes=(),
                 stdin_records=Login)  # fmt: skip
    def one(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        n = 0
        for record in ctx.stdin_records:
            ctx.warn("SEEN", f"saw {record.api_token!r}")
            n += 1
        return {"count": n}

    out, err = io.StringIO(), io.StringIO()
    code = app.run(
        ["one", "--format", "json"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": TEXT}) + "\n"),
        stdout=out,
        stderr=err,
        env={"PROBE_AUDIT_LOG": "0"},
        isatty=False,
    )
    assert code == 0, (out.getvalue(), err.getvalue())
    assert TEXT not in out.getvalue() and TEXT not in err.getvalue()
    assert json.loads(out.getvalue())["warnings"][0]["message"] == "saw [REDACTED]"
