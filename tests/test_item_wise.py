"""Item-wise commands take every item in one call (REQ-C-037)"""

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from conftest import spec_validator

from treaty import App, Arg, Batch, Ctx, Item, ItemError, NoArgs


@dataclass(frozen=True, slots=True)
class DeleteArgs:
    paths: tuple[str, ...] = Arg(
        description="Paths of the notes to delete, one or more", pattern="/notes/[a-z]+[.]md"
    )


@dataclass(frozen=True, slots=True)
class Deleted:
    effect: str


@dataclass(frozen=True, slots=True)
class Move:
    source: str
    target: str


@dataclass(frozen=True, slots=True)
class Moved:
    effect: str
    to: str


def notes_app(acted: list[str]) -> App:
    app = App("notes", version="1.0.0")

    @app.command(
        "delete", description="Delete one or more notes", danger_level="mutating", exit_codes=()
    )
    def delete(args: DeleteArgs, ctx: Ctx) -> Batch[Deleted]:
        items: list[Item[Deleted]] = []
        for path in args.paths:
            acted.append(path)
            if path == "/notes/gone.md":
                items.append(Item(path, error=ItemError("NOT_FOUND", f"No note at {path}")))
            else:
                items.append(Item(path, Deleted(effect="deleted")))
        return Batch(items)

    @app.command(
        "move",
        description="Move notes, one record per stdin line",
        danger_level="mutating",
        exit_codes=(),
        stdin_records=Move,
    )
    def move(args: NoArgs, ctx: Ctx) -> Batch[Moved]:
        items: list[Item[Moved]] = []
        for record in ctx.stdin_records:
            acted.append(record.source)
            items.append(Item(record.source, Moved(effect="updated", to=record.target)))
        return Batch(items)

    return app


def run(app: App, argv: list[str], stdin: str | None = None) -> tuple[int, dict[str, Any]]:
    out = io.StringIO()
    code = app.run(
        argv,
        stdin=None if stdin is None else io.StringIO(stdin),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    envelope = json.loads(out.getvalue())
    spec_validator("response-envelope").validate(envelope)
    return code, envelope


def test_the_manifest_shows_variadic_true_on_the_last_positional() -> None:
    manifest = notes_app([]).manifest()
    spec_validator("manifest-response").validate(manifest)
    *_, last = manifest["commands"]["delete"]["positionals"]
    assert last["name"] == "paths" and last["variadic"] is True and last["required"] is True


def test_three_items_run_in_one_call_and_exit_0() -> None:
    acted: list[str] = []
    paths = ["/notes/a.md", "/notes/b.md", "/notes/c.md"]
    code, envelope = run(notes_app(acted), ["delete", *paths])
    assert code == 0 and envelope["ok"] is True and acted == paths
    assert envelope["data"]["summary"] == {"total": 3, "succeeded": 3, "failed": 0}
    assert [(r["id"], r["ok"]) for r in envelope["data"]["results"]] == [(p, True) for p in paths]


def test_one_item_returns_the_same_shape_with_one_entry() -> None:
    code, envelope = run(notes_app([]), ["delete", "/notes/a.md"])
    assert code == 0 and envelope["data"]["summary"] == {"total": 1, "succeeded": 1, "failed": 0}
    assert envelope["data"]["results"] == [{"id": "/notes/a.md", "ok": True, "effect": "deleted"}]


def test_one_failed_item_lists_every_item_and_exits_3() -> None:
    paths = ["/notes/a.md", "/notes/gone.md", "/notes/c.md"]
    code, envelope = run(notes_app([]), ["delete", *paths])
    assert code == 3 and envelope["ok"] is False
    assert envelope["error"]["code"] == "PARTIAL_FAILURE"
    results = envelope["data"]["results"]
    assert [r["id"] for r in results] == paths
    assert [r["ok"] for r in results] == [True, False, True]
    assert results[1]["error"]["code"] == "NOT_FOUND"
    assert envelope["data"]["summary"] == {"total": 3, "succeeded": 2, "failed": 1}


def test_a_malformed_item_exits_2_naming_it_before_any_item_is_acted_on() -> None:
    acted: list[str] = []
    code, envelope = run(notes_app(acted), ["delete", "/notes/a.md", "/notes/b.md", "B@D"])
    assert code == 2 and acted == []
    assert envelope["error"]["phase"] == "validation"
    context = envelope["error"]["context"]
    assert context["flag"] == "paths" and context["value"] == "B@D"


def test_multi_value_items_come_one_per_stdin_line_or_from_input_file(tmp_path: Path) -> None:
    manifest = notes_app([]).manifest()
    assert manifest["commands"]["move"]["stdin"]["mode"] == "records"
    lines = "".join(
        json.dumps({"source": f"/notes/{n}.md", "target": f"/old/{n}.md"}) + "\n" for n in "ab"
    )
    plan = tmp_path / "moves.jsonl"
    plan.write_text(lines, encoding="utf-8")
    for argv, stdin in ((["move"], lines), (["move", "--input-file", str(plan)], None)):
        acted: list[str] = []
        code, envelope = run(notes_app(acted), argv, stdin)
        assert code == 0 and acted == ["/notes/a.md", "/notes/b.md"], argv
        assert envelope["data"]["summary"] == {"total": 2, "succeeded": 2, "failed": 0}
        assert [r["id"] for r in envelope["data"]["results"]] == acted
