"""A registered scalar whose ``serialize=``, or an output adapter whose ``dump``, returns a
value it would claim again (#720): converting it recursed until ``RecursionError``. It is
refused with the path's declared error, naming the scalar, in one envelope"""

import io
import json
from dataclasses import dataclass
from decimal import Decimal

import pytest

from treaty import App, CliExit, Ctx, Exit, NoArgs


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal


class Model:
    """The base of an output adapter's model family"""


class Card(Model):
    pass


@dataclass(frozen=True, slots=True)
class Charge:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("declined", code="DECLINED", data={"price": Money(Decimal("1.50"))})


def own_type_app() -> App:
    app = App("pay", version="1.0.0")
    app.exit_code("FAILED", 80, description="Failed", retryable=False, side_effects="none")
    app.scalar(Money, parse=lambda s: Money(Decimal(s)), serialize=lambda m: Money(m.amount))
    app.output_adapter(Model, schema=lambda _: {"type": "object"}, dump=lambda m: Card())

    @app.command("data", description="Data", danger_level="safe", exit_codes=())
    def data(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"price": Money(Decimal("1.50"))}

    @app.command("card", description="Card", danger_level="safe", exit_codes=())
    def card(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        return {"card": Card()}

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=["FAILED"])
    def fail(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("failed", context={"price": Money(Decimal("1.50"))})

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
    code = own_type_app().run(argv, stdin=stdin, stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize(
    ("command", "expected", "named"),
    [
        ("data", "INVALID_OUTPUT", "Money"),
        ("card", "INVALID_OUTPUT", "Model"),
        ("fail", "INVALID_EXIT", "Money"),
        ("caught", "INVALID_OUTPUT", "Money"),
    ],
)
def test_a_serialize_that_returns_its_own_type_is_refused_in_one_envelope(
    command: str, expected: str, named: str
) -> None:
    code, out, err = run([command])
    [line] = out.splitlines()
    error = json.loads(line)["error"]
    assert code != 0 and error["code"] == expected
    assert named in error["message"]
    assert "Traceback" not in err


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("data", "INVALID_OUTPUT"),
        ("card", "INVALID_OUTPUT"),
        ("fail", "INVALID_EXIT"),
        ("caught", "INVALID_OUTPUT"),
    ],
)
def test_plain_mode_writes_the_refusal(command: str, expected: str) -> None:
    code, out, err = run([command, "--format", "plain"])
    assert code != 0 and out == ""
    assert expected in err and "Traceback" not in err
