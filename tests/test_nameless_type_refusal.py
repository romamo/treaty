"""#722: data whose type's name can't be read, its metaclass raising on ``__name__`` or
answering with no text, is refused as ``INVALID_OUTPUT`` naming no type, never a
``HANDLER_CRASHED``; in an error's context, as ``INVALID_EXIT``"""

import io
import json
from collections.abc import Callable
from enum import Enum, EnumType
from typing import Any

import pytest

from treaty import App, Batch, Ctx, Exit, NoArgs, Page


class Nameless(type):
    """A metaclass that raises only when the class's name is read"""

    def __getattribute__(cls, name: str) -> object:
        if name in ("__name__", "__qualname__"):
            raise RuntimeError("no name")
        return super().__getattribute__(name)


class NoText:
    """A name that is no text: formatting it raises"""

    def __format__(self, spec: str) -> str:
        raise RuntimeError("no text")


class Textless(type):
    """A metaclass whose class name is not a str"""

    def __getattribute__(cls, name: str) -> object:
        if name in ("__name__", "__qualname__"):
            return NoText()
        return super().__getattribute__(name)


class Ghost(metaclass=Nameless):
    pass


class Mute(metaclass=Textless):
    pass


class Loop(list[object], metaclass=Nameless):
    pass


class Word(str, metaclass=Nameless):
    """Text whose JSON form is a string, no object, array, or null"""


class NamelessEnum(Nameless, EnumType):
    pass


class Selfish(Enum, metaclass=NamelessEnum):
    ME = 1

    def __init__(self, _: int) -> None:
        self._value_ = self


def looped() -> dict[str, object]:
    loop = Loop()
    loop.append(loop)
    return {"v": loop}


type Maker = Callable[[], dict[Any, object]]

VALUES: dict[str, Maker] = {
    "opaque": lambda: {"v": Ghost()},
    "textless": lambda: {"v": Mute()},
    "key": lambda: {Ghost(): 1},
    "textless-key": lambda: {Mute(): 1},
    "loop": looped,
    "member": lambda: {"me": Selfish.ME},
}


def returning(make: Maker) -> Callable[[NoArgs, Ctx], dict[str, object]]:
    def handler(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return make()

    return handler


def nameless_app() -> App:
    app = App("probe", version="1.0.0")
    for name, make in VALUES.items():
        app.command(name, description=name, danger_level="safe", exit_codes=())(returning(make))

    @app.command("ctx", description="Ctx", danger_level="safe", exit_codes=("NOT_FOUND",))
    def ctx(args: NoArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND("missing", context={"v": Ghost(), "ok": 1})

    @app.command("word", description="Word", danger_level="safe", exit_codes=())
    def word(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return Word("x")  # type: ignore[return-value]

    @app.command("batch", description="Batch", danger_level="mutating", exit_codes=())
    def batch(args: NoArgs, ctx: Ctx) -> Batch[dict[str, object]]:
        return Ghost()  # type: ignore[return-value]

    @app.command("page", description="Page", danger_level="safe", exit_codes=(), paginated=True)
    def page(args: NoArgs, ctx: Ctx) -> Page[dict[str, object]]:
        return Ghost()  # type: ignore[return-value]

    return app


def run(argv: list[str]) -> tuple[int, dict[str, object], str]:
    out, err = io.StringIO(), io.StringIO()
    code = nameless_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    return code, json.loads(out.getvalue())["error"], err.getvalue()


@pytest.mark.parametrize(
    ("argv", "words"),
    [
        ("opaque", "cannot serialize a value"),
        ("textless", "cannot serialize a value"),
        ("key", "dict keys must be str"),
        ("textless-key", "dict keys must be str"),
        ("loop", "contains itself"),
        ("member", "holds itself"),
        ("word", "not an object, array, or null"),
        ("batch", "not a treaty.Batch"),
        ("page", "not a list or a treaty.Page"),
    ],
)
def test_data_whose_type_name_cant_be_read_is_refused_not_a_crash(argv: str, words: str) -> None:
    code, error, err = run([argv])
    assert code == 1 and error["code"] == "INVALID_OUTPUT", err
    message = error["message"]
    assert isinstance(message, str) and words in message


def test_a_context_value_whose_type_name_cant_be_read_is_refused_not_a_crash() -> None:
    # Its type reads, so it is no [UNPRINTABLE] value (#651): refused as any value with no
    # JSON form in a context is, naming no type
    code, error, err = run(["ctx"])
    assert code == 1 and error["code"] == "INVALID_EXIT", err
    message = error["message"]
    assert isinstance(message, str) and "cannot serialize a value" in message
