"""A set or frozenset has its secret values redacted as a list's are (#573)"""

import io
import json
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, NoArgs
from treaty._redact import CYCLE, REDACTED, redacted, replacer, scrub

SECRET = "s3cr3t-value"
PIN = 987654
redact = replacer({SECRET, str(PIN)})


@pytest.mark.parametrize("kind", [set, frozenset])
def test_redacted_hides_a_secret_in_a_set(kind: type[frozenset[object]]) -> None:
    shown = redacted({"items": kind({SECRET, PIN, "plain"})}, redact)
    assert shown == {"items": sorted([REDACTED, REDACTED, "plain"])}


@pytest.mark.parametrize("kind", [set, frozenset])
def test_scrub_hides_a_secret_in_a_set(kind: type[frozenset[object]]) -> None:
    shown = scrub("ctx", {"items": kind({SECRET, PIN, "plain"})}, redact)
    assert shown == {"items": sorted([REDACTED, REDACTED, "plain"])}


def test_a_set_with_mixed_items_is_sorted_by_text() -> None:
    # Items of different types are no error: they sort by their text
    assert redacted({SECRET, 2, ("a", 1)}, redact) == [("a", 1), 2, REDACTED]


@pytest.mark.parametrize("kind", [set, frozenset])
def test_a_set_with_nothing_to_hide_is_left_as_it_is(kind: type[frozenset[object]]) -> None:
    value = kind({"plain", 1})
    assert redacted(value, redact) is value
    assert scrub("ctx", value, redact) is value


class Hashed(tuple[object, ...]):
    """A tuple subclass hashed by identity, so it may hold a list and sit in a set"""

    __hash__ = object.__hash__


def test_a_set_holding_a_cyclic_tuple_is_cut() -> None:
    # A set can't hold itself, but can hold a tuple that does (#580)
    inner: list[object] = [SECRET]
    pair = Hashed((1, inner))
    inner.append(pair)
    assert redacted({pair}, redact) == [[1, [REDACTED, CYCLE]]]
    assert scrub("ctx", {pair}, redact) == [[1, [REDACTED, CYCLE]]]


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"items": {self.api_token}, "frozen": frozenset({self.api_token})},
        )


def run_login(fmt: str) -> tuple[str, str]:
    app = App("sets", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Login)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_set_in_an_exit_from_a_records_post_init_is_redacted(fmt: str) -> None:
    out, err = run_login(fmt)
    assert SECRET not in out + err
    if fmt == "json":
        assert json.loads(out)["error"]["context"] == {
            "items": [REDACTED],
            "frozen": [REDACTED],
        }
