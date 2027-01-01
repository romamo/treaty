"""A prompt's flag is text: ``ctx.prompt(flag=)`` refuses any other value by its type,
never its repr, so a namedtuple holding a secret is written nowhere and a list raises no
bare ``TypeError`` (#827)"""

import io
from collections import namedtuple
from dataclasses import dataclass
from typing import Any

import pytest

from treaty import App, Ctx, Flag, RegistrationError
from treaty._prompt import Prompter

Pair = namedtuple("Pair", ["token", "n"])
FLAGS: dict[str, Any] = {"pair": Pair("hunter2", 1), "list": ["hunter2"]}


class Terminal(io.StringIO):
    """Stands in for a terminal on stdin, with the person's typed lines"""

    def isatty(self) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class NameArgs:
    name: str | None = Flag(default=None, description="Name")


def make_app(flag: Any) -> App:
    app = App("askctl", version="1.0.0")

    @app.command("prompt", description="Prompt", danger_level="safe", exit_codes=(),
                 interactive=True)  # fmt: skip
    def prompt(args: NameArgs, ctx: Ctx) -> dict[str, str]:
        return {"name": ctx.prompt("Name", flag=flag)}

    return app


@pytest.mark.parametrize("fmt", ["ndjson", "plain", "json"])
@pytest.mark.parametrize(("kind", "type_name"), [("pair", "Pair"), ("list", "list")])
def test_a_non_text_flag_is_refused_by_its_type(kind: str, type_name: str, fmt: str) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = make_app(FLAGS[kind]).run(
        ["prompt", "--format", fmt],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    written = out.getvalue() + err.getvalue()
    assert code == 1 and "HANDLER_CRASHED" in written
    assert f"ctx.prompt(flag=) takes text, got {type_name}" in written
    assert "hunter2" not in written


def prompter(typed: str) -> Prompter:
    return Prompter(
        command="go",
        declared=True,
        editor_alternatives=(),
        flags=frozenset({"name"}),
        interactive=True,
        assume_yes=False,
        stdin=Terminal(typed),
        stderr=io.StringIO(),
        env={},
    )


@pytest.mark.parametrize(("kind", "type_name"), [("pair", "Pair"), ("list", "list")])
def test_the_refusal_names_the_type_and_not_the_value(kind: str, type_name: str) -> None:
    with pytest.raises(RegistrationError) as raised:
        prompter("demo\n").prompt("Name", flag=FLAGS[kind])
    assert str(raised.value) == f"go: ctx.prompt(flag=) takes text, got {type_name}"


def test_a_text_flag_the_command_lacks_is_refused_as_before() -> None:
    with pytest.raises(RegistrationError, match=r"ctx\.prompt\(flag='nope'\) names no flag"):
        prompter("demo\n").prompt("Name", flag="nope")


class Text(str):
    pass


def test_a_str_subclass_flag_is_still_text() -> None:
    assert prompter("demo\n").prompt("Name", flag=Text("name")) == "demo"
