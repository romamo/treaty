"""An error context that holds itself is cut where it comes back, so the envelope is
written at once (#583): a list holding itself twice doubled json_safe's work per level
up to its depth limit, and the run hung with no envelope."""

import json
import subprocess
import sys

from treaty._envelope import json_safe

PROBE = """
import io, sys
from dataclasses import dataclass
from treaty import App, Ctx, ParseError

@dataclass(frozen=True, slots=True)
class LoopArgs:
    def __post_init__(self) -> None:
        loop = []
        loop += [loop, loop]
        raise ParseError("bad", context={"loop": loop})

app = App("probe", version="1.0.0")

@app.command("fail", description="Fail", danger_level="safe", exit_codes=())
def fail(args: LoopArgs, ctx: Ctx) -> dict[str, bool]:
    return {"ok": True}

app.run(["fail"], stdin=io.StringIO(), stdout=sys.stdout, stderr=io.StringIO(), env={},
        isatty=False)
"""


def test_a_list_holding_itself_twice_in_an_args_refusal_writes_the_envelope() -> None:
    done = subprocess.run(
        [sys.executable, "-c", PROBE],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    error = json.loads(done.stdout)["error"]
    assert error["code"] == "ARG_ERROR"
    assert error["context"] == {"loop": ["[CYCLE]", "[CYCLE]"]}


def test_json_safe_cuts_a_cycle_on_its_path_and_keeps_a_shared_value_whole() -> None:
    loop: list[object] = [1]
    loop.append(loop)
    looped: dict[str, object] = {"n": 1}
    looped["self"] = looped
    assert json_safe({"loop": loop}) == {"loop": [1, "[CYCLE]"]}
    assert json_safe(looped) == {"n": 1, "self": "[CYCLE]"}
    # One list under two keys is no cycle: both show it in full
    shared = [1]
    assert json_safe({"a": shared, "b": shared}) == {"a": [1], "b": [1]}
    # Deep input that holds no cycle still stops at the depth limit
    deep: list[object] = []
    for _ in range(40):
        deep = [deep]
    assert "..." in json.dumps(json_safe(deep))
