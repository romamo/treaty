"""A command's lifecycle on its manifest entry: ``introduced_in``, ``deprecated_in``, and
``replacement`` (ManifestResponse 3.22, REQ-F-075, #462)"""

import io
import json
from typing import Any

from conftest import spec_validator

from treaty import App, Ctx, Deprecated, NoArgs
from treaty._manifest import command_schema
from treaty._values import CommandPath


def lifecycle_app(*, person: bool = False) -> App:
    app = App("tool", version="1.1.0")

    @app.command(
        "jobs.new-sub",
        description="The current way",
        danger_level="safe",
        exit_codes=(),
        introduced_in="1.1.0",
    )
    def new_sub(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command(
        "jobs.old-sub",
        description="The first way",
        danger_level="safe",
        exit_codes=(),
        introduced_in="1.0.0",
        deprecated=Deprecated("1.1.0", replacement="jobs.new-sub"),
    )
    def old_sub(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    @app.command(
        "reports.list",
        description="List reports",
        danger_level="mutating" if person else "safe",
        exit_codes=(),
        requires_person=person,
    )
    def reports(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    return app


def subtree(app: App, group: str) -> dict[str, Any]:
    out = io.StringIO()
    assert app.run([group, "--schema"], stdout=out, stderr=io.StringIO(), env={}) == 0
    data: dict[str, Any] = json.loads(out.getvalue())["data"]
    return data


def test_the_manifest_entry_states_the_commands_lifecycle_at_3_22() -> None:
    built = lifecycle_app().manifest()
    spec_validator("manifest-response").validate(built)
    assert built["schema_version"] == "3.22"
    old = built["commands"]["jobs.old-sub"]
    assert old["introduced_in"] == "1.0.0" and old["deprecated_in"] == "1.1.0"
    assert old["replacement"] == "jobs.new-sub"
    new = built["commands"]["jobs.new-sub"]
    assert new["introduced_in"] == "1.1.0"
    assert "deprecated_in" not in new and "replacement" not in new
    listed = built["commands"]["reports.list"]
    assert not {"introduced_in", "deprecated_in", "replacement"} & listed.keys()


def test_a_manifest_without_a_lifecycle_key_keeps_its_earlier_version() -> None:
    """3.22 only where an entry carries a lifecycle key; 3.21 still marks a person-only
    command, and 3.19 the rest (D-16)"""
    app = lifecycle_app()
    assert subtree(app, "jobs")["schema_version"] == "3.22"
    plain = subtree(app, "reports")
    spec_validator("manifest-response").validate(plain)
    assert plain["schema_version"] == "3.19"
    person = lifecycle_app(person=True)
    assert person.manifest()["schema_version"] == "3.22"
    assert subtree(person, "reports")["schema_version"] == "3.21"


def test_the_schema_keeps_its_key_order_and_bytes() -> None:
    """Only the manifest gains the lifecycle keys; a command's --schema keeps them after
    min_schema_version, as before #462, so schema locks and baselines of it do not move"""
    app = lifecycle_app()
    path = CommandPath("jobs.old-sub")
    entry = command_schema(
        app.commands[path],
        app.exits,
        app.commands,
        builtin=False,
        offered=app.formats,
        media_types=app._media_types,
        max_stdin=app.max_stdin,
        max_line=app.max_line,
    )
    assert list(entry) == [
        "description",
        "danger_level",
        "required_scopes",
        "option_placement",
        "flags",
        "exit_codes",
        "output_schema",
        "parameters",
        "schema_version",
        "min_schema_version",
        "introduced_in",
        "deprecated_in",
        "replacement",
        "security_flags",
    ]
    out = io.StringIO()
    argv = ["jobs", "old-sub", "--schema", "--format", "json"]
    assert app.run(argv, stdout=out, stderr=io.StringIO(), env={}) == 0
    raw = out.getvalue()
    written = raw[raw.index('"data":') : raw.index(',"error":')]
    assert written == '"data":' + json.dumps(entry, sort_keys=True, separators=(",", ":"))
