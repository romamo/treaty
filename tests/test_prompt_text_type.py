"""A prompt's text is text: ``ctx.prompt``, ``ctx.confirm`` and ``ctx.attest`` refuse any
other value by its type, never its repr, so a namedtuple holding a secret is written
nowhere (#782)"""

import io
from collections import namedtuple
from dataclasses import dataclass
from typing import Any

import pytest

from treaty import App, Ctx, Flag, NoArgs, RegistrationError
from treaty._prompt import Prompter

Pair = namedtuple("Pair", ["token", "n"])
SECRET: Any = Pair("hunter2", 1)


class Terminal(io.StringIO):
    """Stands in for a terminal on stdin, with the person's typed lines"""

    def isatty(self) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class NameArgs:
    name: str | None = Flag(default=None, description="Name")


def make_app() -> App:
    app = App("askctl", version="1.0.0")

    @app.command("confirm", description="Confirm", danger_level="safe", exit_codes=(),
                 interactive=True)  # fmt: skip
    def confirm(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        return {"yes": ctx.confirm(SECRET)}

    @app.command("prompt", description="Prompt", danger_level="safe", exit_codes=(),
                 interactive=True)  # fmt: skip
    def prompt(args: NameArgs, ctx: Ctx) -> dict[str, str]:
        return {"name": ctx.prompt(SECRET, flag="name")}

    @app.command("attest", description="Attest", danger_level="mutating", exit_codes=(),
                 requires_person=True)  # fmt: skip
    def attest(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        ctx.attest(SECRET, expected="go")
        return {"effect": "updated"}

    @app.command("expected", description="Attest", danger_level="mutating", exit_codes=(),
                 requires_person=True)  # fmt: skip
    def expected(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        ctx.attest("Type it", expected=SECRET)
        return {"effect": "updated"}

    return app


@pytest.mark.parametrize("fmt", ["ndjson", "plain", "json"])
@pytest.mark.parametrize(
    ("argv", "call"),
    [
        (["confirm"], "ctx.confirm(text=)"),
        (["confirm", "--yes"], "ctx.confirm(text=)"),
        (["prompt"], "ctx.prompt(text=)"),
        (["attest"], "ctx.attest(text=)"),
        (["attest", "--yes"], "ctx.attest(text=)"),
        (["expected"], "ctx.attest(expected=)"),
    ],
)
def test_a_non_text_prompt_is_refused_by_its_type(argv: list[str], call: str, fmt: str) -> None:
    out, err = io.StringIO(), io.StringIO()
    code = make_app().run(
        [*argv, "--format", fmt],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    written = out.getvalue() + err.getvalue()
    assert code == 1 and "HANDLER_CRASHED" in written
    assert f"{call} takes text, got Pair" in written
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
        person=True,
    )


def test_the_refusal_names_the_type_and_not_the_value() -> None:
    with pytest.raises(RegistrationError) as raised:
        prompter("y\n").confirm(SECRET)
    assert str(raised.value) == "go: ctx.confirm(text=) takes text, got Pair"


class Text(str):
    pass


def test_a_str_subclass_is_still_text() -> None:
    assert prompter("y\n").confirm(Text("Go on?")) is True
    assert prompter("demo\n").prompt(Text("Name"), flag="name") == "demo"
    assert prompter("go\n").attest(Text("Type go"), Text("go")).channel == "terminal"
