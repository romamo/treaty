"""A secret used as a mapping key is redacted as it is as a value (#262): in ``Exit``
context, a warning, a log field, the audit log, an exec line, and ``App.call``. Two keys
that redact to the same text both stay, the later one suffixed, never one dropped."""

import io
import json
from collections import namedtuple
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from treaty import App, Ctx, Envelope, Exit, Flag, ParseError
from treaty._redact import redacted, scrub, scrub_fields

PIN = 987654
WORD = "sk_live_abcdef"
ENV = {"PROBE_PIN": str(PIN), "PROBE_WORD": WORD}
ARGV = ["--pin-from-env", "PROBE_PIN", "--word-from-env", "PROBE_WORD"]


@dataclass(frozen=True, slots=True)
class KeyArgs:
    pin: int = Flag(default=0, secret=True, description="Account PIN")
    word: str = Flag(default="", secret=True, description="A string secret")


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: KeyArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.NOT_FOUND(
            "no such account",
            context={
                # Exit context keys are strings: a number's spellings stand in for it
                "by_pin": {str(args.pin): "a", str(float(args.pin)): "b"},
                "by_word": {args.word: 1, f"x-{args.word}": 2, "[REDACTED]": 3},
                args.word: "top",
            },
        )

    @app.command("show", description="Show", danger_level="safe", exit_codes=())
    def show(args: KeyArgs, ctx: Ctx) -> dict[str, object]:
        ctx.warn("SEEN", "keys were seen", by_pin={args.pin: 1}, by_word={args.word: 2})
        ctx.log("checked", **{args.word: 1}, seen={str(args.pin): 2})
        # Command data is no log layer: it is not redacted (REQ-F-034)
        return {"ok": True}

    return app


def run(argv: list[str], *, stdin: str = "", env: Mapping[str, str] = ENV) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    probe_app().run(
        argv, stdin=io.StringIO(stdin), stdout=out, stderr=err, env=dict(env), isatty=False
    )
    return out.getvalue(), err.getvalue()


def assert_context_redacted(context: object) -> None:
    assert context == {
        "by_pin": {"[REDACTED]": "a", "[REDACTED].0": "b"},
        "by_word": {"[REDACTED]": 1, "x-[REDACTED]": 2, "[REDACTED]#2": 3},
        "[REDACTED]": "top",
    }


def test_exit_context_keys_under_main() -> None:
    out, err = run(["fail", *ARGV])
    assert str(PIN) not in out + err and WORD not in out + err
    assert_context_redacted(json.loads(out)["error"]["context"])


def test_exit_context_keys_in_exec_lines() -> None:
    plan = json.dumps({"_cmd": "fail", "pin_from_env": "PROBE_PIN", "word_from_env": "PROBE_WORD"})
    out, _ = run(["exec", "--ignore-errors"], stdin=plan + "\n")
    assert str(PIN) not in out and WORD not in out
    assert_context_redacted(json.loads(out)["error"]["context"])


def test_exit_context_keys_under_app_call() -> None:
    called = probe_app().call(
        "fail", {"pin_from_env": "PROBE_PIN", "word_from_env": "PROBE_WORD"}, env=ENV
    )
    assert isinstance(called, Envelope) and called.error is not None
    assert str(PIN) not in json.dumps(called.to_json()) and WORD not in json.dumps(called.to_json())
    assert_context_redacted(called.error.context)


def test_warning_and_log_field_keys() -> None:
    out, err = run(["show", *ARGV, "-vv"])
    assert str(PIN) not in out + err and WORD not in out + err
    warning = json.loads(out)["warnings"][0]
    assert warning["context"] == {"by_pin": {"[REDACTED]": 1}, "by_word": {"[REDACTED]": 2}}
    lines = [json.loads(line) for line in err.splitlines()]
    [logged] = [line for line in lines if line["message"] == "checked"]
    assert logged["fields"] == {"[REDACTED]": 1, "seen": {"[REDACTED]": 2}}


class Legacy:
    """An exec_fallback that answers with nothing"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        return None


def test_exec_fallback_payload_keys_in_the_audit_log(tmp_path: Path) -> None:
    app = App("bean", version="1.0.0", exec_fallback=Legacy())
    log = tmp_path / "audit.jsonl"
    line = {"_cmd": "old", "password": WORD, "map": {WORD: 1, str(PIN): 2}, WORD: 3}
    app.run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=io.StringIO(),
        stderr=io.StringIO(),
        env={"BEAN_AUDIT_LOG": str(log)},
        isatty=False,
    )
    assert WORD not in log.read_text()
    entry = json.loads(log.read_text())
    assert entry["args"] == {
        "password": "[REDACTED]",
        "map": {"[REDACTED]": 1, "987654": 2},
        "[REDACTED]": 3,
    }


def redact(text: str) -> str:
    return text.replace(WORD, "[REDACTED]").replace(str(PIN), "[REDACTED]")


def test_colliding_keys_all_stay() -> None:
    """A key that redacts to a key already there, or is one, is suffixed, skipping a
    suffix already taken; the numeric key's ``_number`` rule redacts it too"""
    value = {WORD: 1, "[REDACTED]": 2, "[REDACTED]#2": 3, PIN: 4, "plain": 5}
    expected = {
        "[REDACTED]": 1,
        "[REDACTED]#2": 2,
        "[REDACTED]#2#2": 3,
        "[REDACTED]#3": 4,
        "plain": 5,
    }
    assert redacted(value, redact) == expected
    assert scrub("", value, redact) == expected
    assert scrub_fields(value, redact) == expected


def test_a_key_named_like_a_secret_still_hides_its_value() -> None:
    """scrub masks by the original key's name before the key itself is redacted"""
    assert scrub_fields({f"{WORD}_token": "x", "n": 1}, redact) == {
        "[REDACTED]_token": "[REDACTED]",
        "n": 1,
    }


class TupleKeyed:
    """An exec_fallback refusing with a context keyed by a tuple that holds the secret"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        context: dict[object, object] = {(WORD, 1): "t", "nested": {(WORD,): 1}, ("ok",): 2}
        raise ParseError("bad", context=cast(dict[str, object], context))


def test_a_tuple_key_holding_a_secret_is_redacted() -> None:
    """A key that is neither text nor a number is read as the text JSON prints it as"""
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=TupleKeyed()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    assert json.loads(out.getvalue())["error"]["context"] == {
        "([REDACTED], 1)": "t",  # the quoted spelling is replaced whole
        "nested": {"([REDACTED],)": 1},
        "('ok',)": 2,
    }
    assert redacted({(WORD,): 1, ("ok",): 2}, redact) == {"('[REDACTED]',)": 1, ("ok",): 2}


def test_a_tuple_value_is_redacted_as_a_list_is_and_stays_a_tuple() -> None:
    """A tuple's strings and numbers are redacted as a list's are (#562)"""
    value = {"pair": (WORD, PIN, "plain", 1), "nested": [(f"x-{WORD}",)]}
    expected = {
        "pair": ("[REDACTED]", "[REDACTED]", "plain", 1),
        "nested": [("x-[REDACTED]",)],
    }
    assert scrub("", value, redact) == expected
    assert scrub_fields(value, redact) == expected
    assert redacted(value, redact) == expected
    assert type(scrub("", (WORD,), redact)) is tuple
    assert type(redacted((WORD,), redact)) is tuple


Pair = namedtuple("Pair", "token n")


class Two(tuple[object, ...]):
    """A tuple subclass that is no namedtuple"""


def test_a_tuple_subclass_value_is_redacted() -> None:
    """A namedtuple stays one, any other tuple subclass becomes a list (#568)"""
    for walk in (lambda v: scrub("", v, redact), lambda v: redacted(v, redact)):
        shown = walk({"pair": Pair(WORD, PIN), "two": Two((f"x-{WORD}", 1))})
        assert shown == {
            "pair": Pair("[REDACTED]", "[REDACTED]"),
            "two": ["x-[REDACTED]", 1],
        }
        assert isinstance(shown, dict) and type(shown["pair"]) is Pair
        clean = Two(("plain", 1))
        assert walk(clean) is clean  # nothing to hide: a scalar's serialize= still owns it


class Misfielded(tuple[object, ...]):
    """A tuple subclass whose ``_fields`` names fewer items than it holds"""

    _fields = ("token",)


class NamedFallback:
    """An exec_fallback refusing with a namedtuple whose ``token`` field is no declared secret"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"p": Pair("hunter2", 1)})


def test_a_namedtuple_field_named_like_a_secret_hides_its_value() -> None:
    # A namedtuple's field is read under its name, as a mapping's value is under its key
    # (#574); a plain tuple and any other tuple subclass keep their items unnamed
    assert scrub_fields({"token": "hunter2"}) == {"token": "[REDACTED]"}
    shown = scrub_fields({"p": Pair("hunter2", 1)})
    assert shown == {"p": Pair("[REDACTED]", 1)} and type(shown["p"]) is Pair
    assert scrub("", Pair("hunter2", 1)) == Pair("[REDACTED]", 1)
    for unnamed in (("hunter2", 1), Two(("hunter2", 1)), Misfielded(("hunter2", 1))):
        assert scrub_fields({"p": unnamed}) == {"p": unnamed}
    out = io.StringIO()
    App("bean", version="1.0.0", exec_fallback=NamedFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps({"_cmd": "old"}) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert "hunter2" not in out.getvalue()
    assert json.loads(out.getvalue())["error"]["context"] == {"p": ["[REDACTED]", 1]}


class PairFallback:
    """An exec_fallback refusing with a namedtuple that holds the secret in its context"""

    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"pair": Pair(payload["password"], 1)})


def test_a_namedtuple_in_an_exec_fallback_context_is_redacted() -> None:
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=PairFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    assert json.loads(out.getvalue())["error"]["context"] == {"pair": ["[REDACTED]", 1]}


class Checked(Pair):
    """A namedtuple whose own ``_make`` refuses a token it did not issue"""

    @classmethod
    def _make(cls, iterable: Iterable[object]) -> Checked:
        items = list(iterable)
        if not str(items[0]).startswith("sk_"):
            raise ValueError("not a token")
        return cls(*items)


class CheckedFallback:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"pair": Checked(payload["password"], 1)})


class Loose(tuple[object, ...]):
    """A tuple subclass whose ``__eq__`` says it equals anything"""

    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = tuple.__hash__


class Strict(tuple[object, ...]):
    """A tuple subclass whose ``__eq__`` reads an attribute a list does not have"""

    def __eq__(self, other: object) -> bool:
        return bool(self.real == other.real)  # type: ignore[attr-defined]

    __hash__ = tuple.__hash__


def test_a_tuple_subclass_is_redacted_without_its_items_eq() -> None:
    # Whether anything was redacted is not asked of an item's own __eq__: one that says it
    # equals anything kept the secret, one that raises lost the envelope (#568)
    for walk in (lambda v: scrub("", v, redact), lambda v: redacted(v, redact)):
        assert walk(Two((Loose((WORD,)),))) == [["[REDACTED]"]]
        assert walk(Two((Strict((WORD,)),))) == [["[REDACTED]"]]


def test_a_namedtuple_whose_make_raises_is_still_redacted_in_the_envelope() -> None:
    # The class's own _make is user code: any error from it falls back to a list, and the
    # envelope is still written (#568)
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=CheckedFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    assert json.loads(out.getvalue())["error"]["context"] == {"pair": ["[REDACTED]", 1]}


class Refusing(type):
    """A metaclass whose ``__getattr__`` raises for any attribute its classes lack"""

    def __getattr__(cls, name: str) -> object:
        raise RuntimeError(f"no {name}")


class Odd(tuple[object, ...], metaclass=Refusing):
    """A tuple subclass asking whether it is a namedtuple runs its metaclass's code"""


class OddFallback:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"pair": Odd((payload["password"], 1))})


def test_a_tuple_subclass_whose_metaclass_refuses_a_lookup_is_still_redacted() -> None:
    # Looking up _make and _fields on the class is user code too: an error from it falls
    # back to a list, and the envelope is still written (#568)
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    App("bean", version="1.0.0", exec_fallback=OddFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    assert json.loads(out.getvalue())["error"]["context"] == {"pair": ["[REDACTED]", 1]}


class Sealed(tuple[object, ...]):
    """A tuple subclass whose ``__iter__`` raises"""

    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


class SealedFallback:
    def __call__(self, cmd: str, payload: Mapping[str, object]) -> object:
        raise ParseError("bad", context={"pair": Sealed((payload["password"], 1)), "n": 1})


def test_a_tuple_subclass_whose_iter_raises_is_redacted_whole() -> None:
    # Its __iter__ is user code: an error from it writes the whole value as [REDACTED],
    # never its repr, and the envelope is still written (#578)
    for walk in (lambda v: scrub("", v, redact), lambda v: redacted(v, redact)):
        assert walk({"pair": Sealed((WORD, 1)), "n": 1}) == {"pair": "[REDACTED]", "n": 1}
    out = io.StringIO()
    line = {"_cmd": "old", "password": WORD}
    code = App("bean", version="1.0.0", exec_fallback=SealedFallback()).run(
        ["exec"],
        stdin=io.StringIO(json.dumps(line) + "\n"),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert WORD not in out.getvalue()
    envelope = json.loads(out.getvalue())
    assert envelope["error"]["context"] == {"pair": "[REDACTED]", "n": 1}
    assert code == 1 and envelope["meta"]["exit_code"] == 2
    assert envelope["error"]["code"] == "ARG_ERROR"


class SealedPair(Pair):
    """A namedtuple whose ``__iter__`` raises"""

    def __iter__(self) -> Iterator[object]:
        raise RuntimeError("sealed")


def test_a_namedtuple_whose_iter_raises_is_redacted_whole() -> None:
    # Read once, guarded, before its fields are named (#578, #574)
    assert scrub_fields({"p": SealedPair("plain", 1)}) == {"p": "[REDACTED]"}
    shown = scrub_fields({"p": Pair("hunter2", 1)})
    assert shown == {"p": Pair("[REDACTED]", 1)} and type(shown["p"]) is Pair


class Swapped(Pair):
    """A namedtuple whose ``__iter__`` yields its items in another order than its fields"""

    def __iter__(self) -> Iterator[object]:
        return iter((self[1], self[0]))


def test_a_namedtuple_reordering_its_iter_keeps_each_value_under_its_field() -> None:
    # Its items are named in storage order, not its own __iter__'s, so the value stored
    # under token is the one hidden and n keeps its own (#602); tuple equality reads storage
    shown = scrub_fields({"p": Swapped("hunter2", 1)})["p"]
    assert type(shown) is Swapped and shown == ("[REDACTED]", 1)
    shown = redacted(Swapped(WORD, 1), redact)
    assert type(shown) is Swapped and shown == ("[REDACTED]", 1)
