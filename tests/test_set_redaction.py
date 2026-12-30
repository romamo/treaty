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


@dataclass(frozen=True, slots=True)
class CleanLogin:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"items": {self.user}, "frozen": frozenset({self.user})},
        )


def run_login(fmt: str, record: type = Login, *, scalar: bool = False) -> tuple[str, str]:
    app = App("sets", version="1.0.0")
    if scalar:
        app.scalar(set, parse=set, serialize=lambda s: ",".join(sorted(s)))
        app.scalar(frozenset, parse=frozenset, serialize=lambda s: ",".join(sorted(s)))

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=record)  # fmt: skip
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
def test_a_set_in_an_exit_from_a_records_post_init_is_refused(fmt: str) -> None:
    # A set in an Exit context is refused whatever it holds (#597): one holding a secret
    # gets the clean one's INVALID_EXIT, and the secret is written nowhere
    out, err = run_login(fmt)
    clean_out, clean_err = run_login(fmt, CleanLogin)
    assert SECRET not in out + err
    if fmt == "plain":
        assert err == clean_err
        assert err.startswith("sets: INVALID_EXIT: ")
    else:
        error = json.loads(out)["error"]
        assert error == json.loads(clean_out)["error"]
        assert error["code"] == "INVALID_EXIT"
        assert "cannot serialize set" in error["message"]


def test_a_registered_set_scalar_still_serializes_the_set() -> None:
    # A registered scalar still takes the set, and what it writes is redacted (#597)
    out, err = run_login("json", scalar=True)
    assert SECRET not in out + err
    assert json.loads(out)["error"]["context"] == {"items": REDACTED, "frozen": REDACTED}


class Tags(set[object]):
    """A set subclass"""


@dataclass(frozen=True, slots=True)
class TaggedLogin:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"items": Tags({self.api_token})},
        )


def test_a_set_subclass_holding_a_secret_is_refused_under_its_own_name() -> None:
    out, err = run_login("json", TaggedLogin)
    assert SECRET not in out + err
    error = json.loads(out)["error"]
    assert error["code"] == "INVALID_EXIT"
    assert "cannot serialize Tags" in error["message"]


@dataclass(frozen=True, slots=True)
class DataLogin:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            data={"items": {self.api_token}, "frozen": frozenset({self.api_token})},
        )


@dataclass(frozen=True, slots=True)
class CleanDataLogin:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            data={"items": {self.user}, "frozen": frozenset({self.user})},
        )


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_set_in_the_data_of_an_exit_from_a_records_post_init_is_refused(fmt: str) -> None:
    # As in its context (#597), a set in the Exit's data is refused whatever it holds
    # (#641): one holding a secret gets the clean one's INVALID_EXIT, the secret nowhere
    out, err = run_login(fmt, DataLogin)
    clean_out, clean_err = run_login(fmt, CleanDataLogin)
    assert SECRET not in out + err
    if fmt == "plain":
        assert err == clean_err
        assert err.startswith("sets: INVALID_EXIT: ")
    else:
        error = json.loads(out)["error"]
        assert error == json.loads(clean_out)["error"]
        assert error["code"] == "INVALID_EXIT"
        assert "cannot serialize set" in error["message"]


def test_a_registered_set_scalar_still_serializes_the_set_in_data() -> None:
    # A registered scalar still takes the set in the data, and what it writes is redacted
    out, err = run_login("json", DataLogin, scalar=True)
    assert SECRET not in out + err
    assert json.loads(out)["data"] == {"items": REDACTED, "frozen": REDACTED}


class FrozenTags(frozenset[object]):
    """A frozenset subclass"""


@pytest.mark.parametrize("kind", [set, frozenset, Tags, FrozenTags])
def test_redacted_with_sets_keeps_a_set_of_its_type(kind: type[frozenset[object]]) -> None:
    # For a value not yet serialized: the strict serializer still sees the set (#641)
    shown = redacted({"items": kind({SECRET, "plain"})}, redact, sets=True)
    assert isinstance(shown, dict)
    assert type(shown["items"]) is kind
    assert shown["items"] == {REDACTED, "plain"}


def test_redacted_with_sets_lists_a_set_whose_redacted_item_is_unhashable() -> None:
    # A tuple subclass holding a secret becomes a list, which no set can hold
    assert redacted({Hashed((SECRET,))}, redact, sets=True) == [[REDACTED]]


class Collides:
    """Hashed as the redacted text is, its __eq__ raising for another type"""

    def __hash__(self) -> int:
        return hash(REDACTED)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Collides):
            raise ValueError("not comparable")
        return True

    def __str__(self) -> str:
        return "collides"


@dataclass(frozen=True, slots=True)
class CollidingDataLogin:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            data={"items": {Collides(), self.api_token}},
        )


def test_an_items_raising_eq_in_a_rebuilt_set_is_no_crash() -> None:
    # Rebuilding the set compares its items by their own __eq__, user code (D-2): one
    # that raises leaves the set the sorted list it was, never a HANDLER_CRASHED
    out, err = run_login("json", CollidingDataLogin)
    assert SECRET not in out + err
    assert json.loads(out)["error"]["code"] == "INVALID_EXIT"
