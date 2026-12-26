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


def moves(*records: dict[str, object]) -> str:
    return "".join(json.dumps(r) + "\n" for r in records)


A = {"source": "/notes/a.md", "target": "/old/a.md"}
B = {"source": "/notes/b.md", "target": "/old/b.md"}


def test_a_malformed_record_exits_2_naming_it_before_any_record_is_acted_on(
    tmp_path: Path,
) -> None:
    # REQ-C-037, REQ-C-006: stdin, --input-file and an exec line's input_lines alike (#526)
    lines = moves(A, B, {"source": "/notes/c.md"})
    plan = tmp_path / "moves.jsonl"
    plan.write_text(lines, encoding="utf-8")
    exec_line = json.dumps({"_cmd": "move", "input_lines": lines.splitlines()}) + "\n"
    for argv, stdin in (
        (["move"], lines),
        (["move", "--input-file", str(plan)], None),
        (["exec"], exec_line),
    ):
        acted: list[str] = []
        code, envelope = run(notes_app(acted), argv, stdin)
        assert acted == [] and envelope["meta"]["exit_code"] == 2, argv
        assert code == (1 if argv == ["exec"] else 2)  # a plan with a failed line exits 1
        error = envelope["error"]
        assert error["code"] == "ARG_ERROR" and error["phase"] == "validation"
        assert error["context"] == {"line": 3, "field": "target"}
        assert error["message"] == "Line 3 lacks target."


def test_validate_only_checks_a_batch_s_records_and_runs_no_handler(tmp_path: Path) -> None:
    # --validate-only reads a batch's records as a real run does, then stops (#543)
    lines = moves(A, B, {"source": "/notes/c.md"})
    plan = tmp_path / "moves.jsonl"
    plan.write_text(lines, encoding="utf-8")
    exec_line = (
        json.dumps({"_cmd": "move", "validate_only": True, "input_lines": lines.splitlines()})
        + "\n"
    )
    for argv, stdin in (
        (["move", "--validate-only"], lines),
        (["move", "--validate-only", "--input-file", str(plan)], None),
        (["exec"], exec_line),
    ):
        acted: list[str] = []
        code, envelope = run(notes_app(acted), argv, stdin)
        assert acted == [] and envelope["meta"]["exit_code"] == 2, argv
        assert code == (1 if argv == ["exec"] else 2)
        error = envelope["error"]
        assert error["code"] == "ARG_ERROR" and error["phase"] == "validation"
        assert error["context"] == {"line": 3, "field": "target"}
    acted = []
    code, envelope = run(notes_app(acted), ["move", "--validate-only"], moves(A, B))
    assert code == 0 and acted == [] and envelope["meta"]["validation_only"] is True
    err = io.StringIO()
    code = notes_app(acted).run(
        ["move", "--validate-only", "--format", "plain"],
        stdin=io.StringIO(lines),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 2 and acted == [] and "Line 3 lacks target." in err.getvalue()


def test_every_malformed_record_of_a_batch_is_listed_at_once() -> None:
    acted: list[str] = []
    lines = moves({"source": 3, "target": "/old/x.md"}, A) + "{not json\n"
    code, envelope = run(notes_app(acted), ["move"], lines)
    assert code == 2 and acted == []
    errors = envelope["error"]["errors"]
    assert [e["context"] for e in errors] == [{"line": 1, "field": "source"}, {"line": 3}]


def test_an_upstream_failure_in_a_batch_acts_on_no_record() -> None:
    failed = {"ok": False, "data": None, "warnings": [], "meta": {"exit_code": 4},
              "error": {"code": "FEED_GONE", "message": "gone"}}  # fmt: skip
    acted: list[str] = []
    code, envelope = run(notes_app(acted), ["move"], moves(A, B, failed))
    assert code == 1 and acted == []
    assert envelope["error"]["code"] == "UPSTREAM_FAILED"


@dataclass(frozen=True, slots=True)
class Fragile:
    source: str

    def __post_init__(self) -> None:
        if self.source == "/notes/bug.md":
            raise RuntimeError("a bug in the record type")


def test_a_record_type_that_crashes_is_reported_before_any_record_is_acted_on() -> None:
    app = App("fragile", version="1.0.0")
    acted: list[str] = []

    @app.command("touch", description="Touch notes", danger_level="mutating", exit_codes=(),
                 stdin_records=Fragile)  # fmt: skip
    def touch(args: NoArgs, ctx: Ctx) -> Batch[Moved]:
        acted.extend(r.source for r in ctx.stdin_records)
        return Batch([])

    stdin = moves({"source": "/notes/a.md"}, {"source": "/notes/bug.md"})
    code, envelope = run(app, ["touch"], stdin)
    assert code == 1 and acted == []
    assert envelope["error"]["code"] == "HANDLER_CRASHED"
