"""A bare call off a terminal: help on stderr, REQ-F-048's JSON object alone on stdout, and
nothing written (REQ-F-068, spec v1.19.0)"""

import io
import json
from dataclasses import dataclass
from pathlib import Path

from conftest import spec_validator

from treaty import App, Ctx, NoArgs


@dataclass(frozen=True, slots=True)
class Shown:
    name: str


def notes_app() -> App:
    app = App("notes", version="1.0.0", description="Keep notes")

    @app.command("show", description="Show a note", danger_level="safe", exit_codes=())
    def show(args: NoArgs, ctx: Ctx) -> Shown:
        return Shown("a")

    return app


def test_a_bare_call_off_a_terminal_writes_help_on_stderr_and_one_json_object_on_stdout(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "NOTES_AUDIT_LOG": "1",
    }
    out, err = io.StringIO(), io.StringIO()
    code = notes_app().run([], stdout=out, stderr=err, env=env, isatty=False)
    assert code == 0
    [line] = out.getvalue().splitlines()
    envelope = json.loads(line)
    spec_validator("response-envelope").validate(envelope)
    assert envelope["ok"] is True and envelope["data"] is None
    assert envelope["meta"]["help"] is True and envelope["meta"]["schema_ref"] == "--schema"
    assert "show" in err.getvalue() and "Show a note" in err.getvalue()
    assert "Show a note" not in out.getvalue()
    assert list(home.iterdir()) == []
    # The same env does write the audit log on a real command, so the check above isn't vacuous
    notes_app().run(["show"], stdout=io.StringIO(), stderr=io.StringIO(), env=env, isatty=False)
    assert (home / "state" / "notes" / "audit.jsonl").is_file()
