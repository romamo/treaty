"""A handler that catches a record's ``treaty.Exit`` and returns its context writes it in a
success envelope, which the run does not redact as it does an error's: the record path
redacts the context with the record's secrets, as it does the data (#684)"""

import io
import json
from collections import namedtuple
from dataclasses import dataclass

import pytest

from treaty import App, CliExit, Ctx, Exit, NoArgs

SECRET = "s3cr3t-value-684"

Pair = namedtuple("Pair", ["label", "n"])


@dataclass(frozen=True, slots=True)
class Held:
    note: str


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={
                "note": f"seen {self.api_token}",
                "nested": [{"again": self.api_token}],
                "pair": Pair(self.api_token, 1),
                "held": Held(f"seen {self.api_token}"),
                "user": self.user,
            },
        )


def run_caught(fmt: str) -> tuple[int, str, str]:
    app = App("noted", version="1.0.0")

    @app.command("caught", description="Catch it", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def caught(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            for _ in ctx.stdin_records:
                pass
        except CliExit as exc:
            return {"caught": exc.context}
        return {}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["caught", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_the_context_of_a_caught_exit_from_a_records_post_init_is_redacted(fmt: str) -> None:
    status, out, err = run_caught(fmt)
    assert status == 0, err
    assert SECRET not in out + err
    if fmt == "json":
        assert json.loads(out)["data"]["caught"] == {
            "note": "seen [REDACTED]",
            "nested": [{"again": "[REDACTED]"}],
            "pair": ["[REDACTED]", 1],
            "held": {"note": "seen [REDACTED]"},
            "user": "ann",
        }
    else:
        assert "caught.note: seen [REDACTED]" in out
        assert "caught.held.note: seen [REDACTED]" in out
        assert "caught.user: ann" in out
