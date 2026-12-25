"""A command's lifecycle on its manifest entry: ``introduced_in``, ``deprecated_in``, and
``replacement`` (ManifestResponse 3.22, REQ-F-075, #462)"""

import io
import json
from typing import Any

from conftest import spec_validator

from treaty import App, Ctx, Deprecated, NoArgs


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
