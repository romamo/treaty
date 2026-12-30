"""A handler's error context that holds itself is checked for ``treaty.External`` with
the cycle cut, so the envelope is written at once (#595): a list holding itself twice
doubled holds_external's work per level up to its depth limit, and the run hung."""

import json
import subprocess
import sys

from treaty import External
from treaty._out import holds_external

PROBE = """
import io, sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from treaty import App, Ctx, External, ParseError

@dataclass(frozen=True, slots=True)
class NoArgs:
    pass

@dataclass
class Node:
    a: object = None
    b: object = None

@dataclass
class Fork:
    a: object = field(init=False)
    b: object = field(init=False)

    def __getattr__(self, name):
        return Fork()

class Fresh(Mapping):
    def __getitem__(self, key):
        return Fresh()

    def __iter__(self):
        yield "k"

    def __len__(self):
        return 1

app = App("probe", version="1.0.0")

@app.command("fail", description="Fail", danger_level="safe", exit_codes=())
def fail(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
    loop = []
    loop += [loop, loop]
    context = {"loop": loop}
    if sys.argv[1] == "node-list":
        node = Node()
        node.a = [node, node]
        context = {"loop": node}
    if sys.argv[1] == "node-self":
        node = Node()
        node.a = node.b = node
        context = {"loop": node}
    if sys.argv[1] == "fork":
        context = {"loop": Fork()}
    if sys.argv[1] == "fresh":
        context = {"loop": Node(Fresh())}
    if sys.argv[1] == "external":
        context["output"] = [External("child output")]
    raise ParseError("bad", context=context)

app.run(["fail"], stdin=io.StringIO(), stdout=sys.stdout, stderr=io.StringIO(), env={},
        isatty=False)
"""


def _error(case: str) -> dict[str, object]:
    done = subprocess.run(
        [sys.executable, "-c", PROBE, case],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    error = json.loads(done.stdout)["error"]
    assert isinstance(error, dict)
    return error


def test_a_list_holding_itself_twice_in_a_handler_parse_error_writes_the_envelope() -> None:
    error = _error("plain")
    # From a handler, something already ran: VALIDATION_AFTER_START, not ARG_ERROR
    assert error["code"] == "VALIDATION_AFTER_START"
    assert error["context"] == {"loop": ["[CYCLE]", "[CYCLE]"]}


def test_an_external_after_a_cycle_in_a_handler_parse_error_context_is_still_found() -> None:
    error = _error("external")
    assert error["code"] == "INVALID_EXIT"
    assert "treaty.External" in str(error["message"])


def test_a_dataclass_holding_itself_twice_in_a_handler_parse_error_writes_the_envelope() -> None:
    # #616 walks a dataclass's fields; a cycle through one is cut as a container's is
    for case in ("node-list", "node-self"):
        error = _error(case)
        assert error["code"] == "VALIDATION_AFTER_START", case


def test_a_dataclass_whose_two_field_reads_each_make_a_fresh_one_writes_the_envelope() -> None:
    # Each read doubles the walk per level up to the recursion limit, though its text fails
    # at once; past a fixed number of field reads nothing proves it holds no External
    error = _error("fork")
    assert error["code"] == "INVALID_EXIT"


def test_a_dataclass_holding_a_mapping_whose_reads_make_fresh_ones_writes_the_envelope() -> None:
    # Each read of the mapping in the field makes a fresh mapping, so no id repeats and
    # the walk never ended; a container counts against the walk's limit as a dataclass does
    error = _error("fresh")
    assert error["code"] == "INVALID_EXIT"


def test_holds_external_finds_one_inside_a_cyclic_container_or_a_shared_one() -> None:
    loop: list[object] = []
    loop += [loop, loop, [External("x")]]
    assert holds_external({"loop": loop})
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert not holds_external(cyclic)
    assert not holds_external(frozenset({(1, (2,))}))
    # One container under two keys is no cycle: the External in it is found
    shared = [External("x")]
    assert holds_external({"a": shared, "b": shared})
