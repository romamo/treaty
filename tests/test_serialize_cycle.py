"""Two registered scalars whose ``serialize=`` results convert into each other, or an
output adapter whose ``dump`` returns another subclass of its own base, recursed until
``RecursionError`` (#820). The cycle is refused with the path's declared error, naming
the scalar it returns to, in one envelope; a chain that ends in a JSON form converts"""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, CliExit, Ctx, Exit, NoArgs
from treaty._redact import redacted


@dataclass(frozen=True, slots=True)
class Ping:
    v: str


@dataclass(frozen=True, slots=True)
class Pong:
    v: str


@dataclass(frozen=True, slots=True)
class Tick:
    v: str


@dataclass(frozen=True, slots=True)
class Tock:
    v: str


class Model:
    """The base of an output adapter's model family"""


class Card(Model):
    pass


class Badge(Model):
    pass


def dumped(m: Model) -> Model:
    """Each model as the other subclass of its base, so the forms alternate"""
    return Badge() if isinstance(m, Card) else Card()


@dataclass(frozen=True, slots=True)
class Charge:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("declined", code="DECLINED", data={"ping": Ping("x")})


def cycle_app() -> App:
    app = App("pay", version="1.0.0")
    app.exit_code("FAILED", 80, description="Failed", retryable=False, side_effects="none")
    app.scalar(Ping, parse=Ping, serialize=lambda p: Pong(p.v))
    app.scalar(Pong, parse=Pong, serialize=lambda p: Ping(p.v))
    app.scalar(Tick, parse=Tick, serialize=lambda t: Tock(t.v))
    app.scalar(Tock, parse=Tock, serialize=lambda t: t.v)
    app.output_adapter(Model, schema=lambda _: {"type": "object"}, dump=dumped)

    @app.command("data", description="Data", danger_level="safe", exit_codes=())
    def data(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"ping": Ping("x")}

    @app.command("card", description="Card", danger_level="safe", exit_codes=())
    def card(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"card": Card()}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=["FAILED"])
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("failed", context={"ping": Ping("x")})

    @app.command("chain", description="Chain", danger_level="safe", exit_codes=())
    def chain(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"tick": Tick("x")}

    @app.command("caught", description="Caught", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Charge)  # fmt: skip
    def caught(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            for _ in ctx.stdin_records:
                pass
        except CliExit as exc:
            return {"caught": exc.data}
        return {}

    return app


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    stdin = io.StringIO(json.dumps({"user": "ann", "api_token": "tok-9f8e7d6c5b4a"}) + "\n")
    code = cycle_app().run(argv, stdin=stdin, stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize(
    ("command", "expected", "named"),
    [
        ("data", "INVALID_OUTPUT", "Ping"),
        ("card", "INVALID_OUTPUT", "Model"),
        ("fail", "INVALID_EXIT", "Ping"),
        ("caught", "INVALID_OUTPUT", "Ping"),
    ],
)
def test_a_serialize_cycle_is_refused_in_one_envelope(
    command: str, expected: str, named: str
) -> None:
    code, out, err = run([command])
    [line] = out.splitlines()
    error = json.loads(line)["error"]
    assert code != 0 and error["code"] == expected
    assert named in error["message"]
    assert "Traceback" not in err


def test_a_chain_that_ends_in_a_json_form_converts() -> None:
    code, out, _ = run(["chain"])
    assert code == 0
    assert json.loads(out)["data"] == {"tick": "x"}


def test_redaction_leaves_a_dump_cycle_for_the_serializer() -> None:
    # A caught record Exit's data is redacted through each value's dump first: a dump that
    # returns another subclass of its base is stepped on until a form comes back, then the
    # value is left as it is, for the serializer to refuse
    adapters = cycle_app().scalars.adapters
    steps: list[type] = []

    def serial(value: object) -> object:
        adapter = adapters.for_value(value)
        if adapter is None:
            return value
        steps.append(type(value))
        return adapters.dump(value, adapter)

    card = Card()
    out = redacted({"card": card}, str, cut=False, sets=True, serial=serial)
    assert isinstance(out, dict) and out["card"] is card
    assert steps == [Card, Badge]
