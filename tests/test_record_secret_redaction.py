"""A record that fails to build never echoes its secret-named fields' values (#544)"""

import io
import json
import pathlib
from collections import namedtuple
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from treaty import App, Batch, CliExit, Ctx, Exit, Item, NoArgs, ParseError
from treaty._redact import redacted, replacer, scrub, scrub_fields
from treaty._schema import MAX_OUTPUT_DEPTH
from treaty._values import InvalidValue

SECRET = "tok-9f8e7d6c5b4a"
OTHER = "other-credential-42"
"""A credential that is not the record's own secret"""


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        if self.user == "parse":
            raise ParseError(
                f"api_token {self.api_token!r} of {self.user} is revoked",
                context={"field": "api_token", "value": self.api_token},
                suggestion=f"replace {self.api_token} with a live token",
            )
        if self.user == "invalid":
            raise InvalidValue(f"api_token {self.api_token} of {self.user} is revoked")


@dataclass(frozen=True, slots=True)
class ApiKey:
    value: str


def _parse_key(raw: str) -> ApiKey:
    if raw.startswith("tok-"):
        raise ValueError(f"no such key {raw}")
    return ApiKey(raw)


@dataclass(frozen=True, slots=True)
class Keyed:
    user: str
    api_key: ApiKey


@dataclass(frozen=True, slots=True)
class Done:
    effect: str


def login_app() -> App:
    app = App("logins", version="1.0.0")
    app.scalar(ApiKey, parse=_parse_key)

    @app.command("count", description="Count logins", danger_level="safe", exit_codes=(),
                 stdin_records=Login)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        return Batch([Item(r.user, Done(effect="revoked")) for r in ctx.stdin_records])

    @app.command("keys", description="Count keys", danger_level="safe", exit_codes=(),
                 stdin_records=Keyed)  # fmt: skip
    def keys(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    return app


def run(argv: list[str], stdin: str, fmt: str) -> tuple[dict, str]:
    out, err = io.StringIO(), io.StringIO()
    login_app().run(
        [*argv, "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    text = out.getvalue() + err.getvalue()
    envelope = json.loads(out.getvalue()) if fmt == "json" else {}
    return envelope, text


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize(
    ("command", "code"), [("count", "RECORD_INVALID"), ("revoke", "ARG_ERROR")]
)
@pytest.mark.parametrize("user", ["parse", "invalid"])
def test_a_record_that_fails_to_build_redacts_its_secret_fields(
    fmt: str, command: str, code: str, user: str
) -> None:
    # Lazy streaming (RECORD_INVALID) and a Batch's read-ahead (ARG_ERROR) alike
    stdin = json.dumps({"user": user, "api_token": SECRET}) + "\n"
    envelope, text = run([command], stdin, fmt)
    assert SECRET not in text
    assert "[REDACTED]" in text and f"of {user} is revoked" in text  # the rest stays
    if fmt == "json":
        assert envelope["error"]["code"] == code
        assert SECRET not in json.dumps(envelope)


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_secret_scalar_whose_parser_echoes_the_value_is_redacted(fmt: str) -> None:
    stdin = json.dumps({"user": "ann", "api_key": SECRET}) + "\n"
    envelope, text = run(["keys"], stdin, fmt)
    assert SECRET not in text
    if fmt == "json":
        assert envelope["error"]["code"] == "RECORD_INVALID"
        assert envelope["error"]["context"]["field"] == "api_key"


def test_a_short_secret_does_not_blank_unrelated_text() -> None:
    # A one-letter token would replace every "e" in the message; it is left as it is
    stdin = json.dumps({"user": "parse", "api_token": "e"}) + "\n"
    envelope, _ = run(["count"], stdin, "json")
    assert "of parse is revoked" in envelope["error"]["message"]


def test_a_failing_record_without_secret_fields_keeps_its_message() -> None:
    stdin = json.dumps({"user": "ann"}) + "\n"
    envelope, _ = run(["count"], stdin, "json")
    assert envelope["error"]["message"].startswith("Line 1 lacks api_token")


@dataclass(frozen=True, slots=True)
class Revoked:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"api_token {self.api_token!r} of {self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"user": self.user, "seen": [{"value": self.api_token}]},
            suggestion=f"replace {self.api_token} with a live token",
        )


def revoked_app() -> App:
    app = App("revoked", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Revoked)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=("CONFLICT",), stdin_records=Revoked)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        return Batch([Item(r.user, Done(effect="revoked")) for r in ctx.stdin_records])

    return app


@pytest.mark.parametrize("verbosity", [[], ["-v"], ["--debug"]])
@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_an_exit_from_a_records_post_init_redacts_its_secret_fields(
    command: str, fmt: str, verbosity: list[str]
) -> None:
    # Lazy streaming and a Batch's read-ahead alike (#547): the author's code and exit
    # status stay, the secret-named field's value does not
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = revoked_app().run(
        [command, "--format", fmt, *verbosity],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    text = out.getvalue() + err.getvalue()
    assert SECRET not in text
    assert "[REDACTED]" in text and "of ann is revoked" in text
    assert status == 6
    if fmt == "json":
        error = json.loads(out.getvalue())["error"]
        assert error["code"] == "TOKEN_REVOKED"
        assert error["context"]["user"] == "ann"
        assert error["context"]["seen"] == [{"value": "[REDACTED]"}]  # nested, too
        assert error["suggestion"] == "replace [REDACTED] with a live token"


@dataclass(frozen=True, slots=True)
class Named:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"user": self.user, "api_token": OTHER, "seen": [{"password": OTHER}]},
        )


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_secret_named_key_in_an_exit_from_a_records_post_init_is_masked(fmt: str) -> None:
    # Its value is masked by the key's name, though it is not the record's own secret
    app = App("named", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Named)  # fmt: skip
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
    assert OTHER not in out.getvalue() + err.getvalue()
    if fmt == "json":
        assert json.loads(out.getvalue())["error"]["context"] == {
            "user": "ann",
            "api_token": "[REDACTED]",
            "seen": [{"password": "[REDACTED]"}],
        }


@dataclass(frozen=True, slots=True)
class Paired:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={"user": self.user, "pair": (self.api_token, 1)},
        )


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_tuple_in_an_exit_from_a_records_post_init_is_redacted(fmt: str) -> None:
    # A tuple's strings are redacted as a list's are (#562)
    app = App("paired", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Paired)  # fmt: skip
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
    assert SECRET not in out.getvalue() + err.getvalue()
    if fmt == "json":
        assert json.loads(out.getvalue())["error"]["context"]["pair"] == ["[REDACTED]", 1]


Pair = namedtuple("Pair", "token n")


class Two(tuple[object, ...]):
    """A tuple subclass that is no namedtuple"""


@dataclass(frozen=True, slots=True)
class Subclassed:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"{self.user} is revoked",
            code="TOKEN_REVOKED",
            context={
                "pair": Pair(self.api_token, 1),
                "two": Two((self.api_token, 2)),
                "clean": Two((self.user, 3)),
            },
        )


def subclassed_app(*, scalars: bool) -> App:
    app = App("subclassed", version="1.0.0")
    if scalars:
        app.scalar(Pair, parse=Pair._make, serialize=lambda v: f"pair:{v.token}|{v.n}")
        app.scalar(Two, parse=Two, serialize=lambda v: "two:" + "|".join(map(str, v)))

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Subclassed)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    return app


def run_subclassed(fmt: str, *, scalars: bool) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    subclassed_app(scalars=scalars).run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_tuple_subclass_in_an_exit_from_a_records_post_init_is_redacted(fmt: str) -> None:
    # A namedtuple's and any other tuple subclass's items are redacted (#568)
    out, err = run_subclassed(fmt, scalars=False)
    assert SECRET not in out + err
    if fmt == "json":
        assert json.loads(out)["error"]["context"] == {
            "pair": ["[REDACTED]", 1],
            "two": ["[REDACTED]", 2],
            "clean": ["ann", 3],
        }


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_scalar_tuple_subclass_still_serializes_through_its_scalar(fmt: str) -> None:
    # A namedtuple stays one, so its serialize= runs on the redacted items; a subclass
    # with nothing to hide reaches its serialize= as it is (#568)
    out, err = run_subclassed(fmt, scalars=True)
    assert SECRET not in out + err
    if fmt == "json":
        context = json.loads(out)["error"]["context"]
        assert context["pair"] == "pair:[REDACTED]|1"
        assert context["clean"] == "two:ann|3"


@dataclass(frozen=True, slots=True)
class Leaky:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            f"the token of {self.user} is revoked",
            code="TOKEN_REVOKED",
            detail=f"bad {self.api_token} for {self.user}",
            fix_command=f"leaky count --token {self.api_token}",
            fix_required=f"rotate {self.api_token} first",
            conflict_id=self.api_token,
            data={
                "user": self.user,
                "note": f"rejected {self.api_token}",
                "seen": [self.api_token, {"value": self.api_token}],
            },
        )


def leaky_app() -> App:
    app = App("leaky", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Leaky)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=("CONFLICT",), stdin_records=Leaky)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        return Batch([Item(r.user, Done(effect="revoked")) for r in ctx.stdin_records])

    return app


@pytest.mark.parametrize("verbosity", [[], ["-v"], ["--debug"]])
@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_an_exit_from_a_records_post_init_redacts_its_detail_fix_and_data(
    command: str, fmt: str, verbosity: list[str]
) -> None:
    # #552: detail, fix_command and data reach the envelope too, nested data included
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = leaky_app().run(
        [command, "--format", fmt, *verbosity],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    text = out.getvalue() + err.getvalue()
    assert SECRET not in text
    assert status == 6
    if fmt == "json":
        envelope = json.loads(out.getvalue())
        error = envelope["error"]
        assert error["code"] == "TOKEN_REVOKED"
        assert error["detail"] == "bad [REDACTED] for ann"
        assert error["fix_command"] == "leaky count --token [REDACTED]"
        assert error["fix_required"] == "rotate [REDACTED] first"
        assert error["conflict_id"] == "[REDACTED]"
        assert envelope["data"] == {
            "user": "ann",
            "note": "rejected [REDACTED]",
            "seen": ["[REDACTED]", {"value": "[REDACTED]"}],
        }


def test_a_short_secret_leaves_detail_fix_and_data_as_they_are() -> None:
    # A one-letter token is too short to redact: nothing else in the Exit changes
    out = io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": "e"}) + "\n"
    leaky_app().run(
        ["count", "--format", "json"],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    envelope = json.loads(out.getvalue())
    assert envelope["error"]["detail"] == "bad e for ann"
    assert envelope["error"]["fix_command"] == "leaky count --token e"
    assert envelope["data"] == {"user": "ann", "note": "rejected e", "seen": ["e", {"value": "e"}]}


@dataclass(frozen=True, slots=True)
class Pinned:
    user: str
    secret_pin: int

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            "the pin is revoked",
            code="TOKEN_REVOKED",
            data={"user": self.user, "pin": self.secret_pin, "seen": [self.secret_pin]},
        )


def test_a_numeric_secret_in_an_exits_data_is_redacted_as_in_its_context() -> None:
    # #552: an int secret field in data, as a number, is no less handed out
    app = App("pinned", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Pinned)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    out = io.StringIO()
    stdin = json.dumps({"user": "ann", "secret_pin": 98765432}) + "\n"
    status = app.run(
        ["count", "--format", "json"],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=io.StringIO(),
        env={},
        isatty=False,
    )
    assert status == 6
    envelope = json.loads(out.getvalue())
    assert envelope["data"] == {"user": "ann", "pin": "[REDACTED]", "seen": ["[REDACTED]"]}


@dataclass(frozen=True, slots=True)
class Shaped:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            "the token is revoked",
            code="TOKEN_REVOKED",
            data={"pair": Pair(self.api_token, 1), "two": Two((self.api_token, 2))},
        )


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_tuple_subclass_in_an_exits_data_is_redacted(fmt: str) -> None:
    # #552: data is redacted as a context is, a namedtuple's and any other tuple
    # subclass's items too (#568)
    app = App("shaped", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Shaped)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert SECRET not in out.getvalue() + err.getvalue()
    assert status == 6
    if fmt == "json":
        data = json.loads(out.getvalue())["data"]
        assert data == {"pair": ["[REDACTED]", 1], "two": ["[REDACTED]", 2]}


@dataclass(frozen=True, slots=True)
class Creds:
    user: str
    note: str


@dataclass(frozen=True, slots=True)
class Wrapped:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT(
            "the token is revoked",
            code="TOKEN_REVOKED",
            data=Creds(user=self.user, note=f"seen {self.api_token}"),
        )


def wrapped_app() -> App:
    app = App("wrapped", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Wrapped)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        return {"count": sum(1 for _ in ctx.stdin_records)}

    @app.command("revoke", description="Revoke logins", danger_level="mutating",
                 exit_codes=("CONFLICT",), stdin_records=Wrapped)  # fmt: skip
    def revoke(args: NoArgs, ctx: Ctx) -> Batch[Done]:
        return Batch([Item(r.user, Done(effect="revoked")) for r in ctx.stdin_records])

    return app


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("command", ["count", "revoke"])
def test_a_dataclass_in_an_exits_data_is_redacted(command: str, fmt: str) -> None:
    # #560: a dataclass is left as it is before the run serializes it, so its strings are
    # redacted once serialized, its fields kept
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = wrapped_app().run(
        [command, "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert SECRET not in out.getvalue() + err.getvalue()
    assert status == 6
    if fmt == "json":
        data = json.loads(out.getvalue())["data"]
        assert data == {"user": "ann", "note": "seen [REDACTED]"}


@dataclass(frozen=True, slots=True)
class Noted:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("the token is revoked", code="TOKEN_REVOKED",
                            data={"note": self.api_token})  # fmt: skip


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_the_data_of_a_caught_exit_from_a_records_post_init_is_redacted(fmt: str) -> None:
    # A handler that catches the Exit and returns its data writes it in a success
    # envelope, which the run does not redact as it does an error's: the record path does
    app = App("noted", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=(), stdin_records=Noted)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            list(ctx.stdin_records)
        except CliExit as exc:
            return {"caught": exc.data}
        return {}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    assert status == 0
    assert SECRET not in out.getvalue() + err.getvalue()
    if fmt == "json":
        assert json.loads(out.getvalue())["data"] == {"caught": {"note": "[REDACTED]"}}
    else:
        assert "caught.note: [REDACTED]" in out.getvalue()


@dataclass(frozen=True, slots=True)
class Held:
    """A dataclass in an Exit's data: one field named for a secret, one not"""

    api_token: str
    note: str


@dataclass(frozen=True, slots=True)
class Holding:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        held = Held(api_token=self.api_token, note=f"seen {self.api_token}")
        raise Exit.CONFLICT(
            "the token is revoked",
            code="TOKEN_REVOKED",
            data={"held": held, "nested": [{"again": held}], "clean": Held("x", self.user)},
        )


def caught_app(record: type) -> App:
    app = App("caught", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=record)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            for _ in ctx.stdin_records:
                pass
        except CliExit as exc:
            return {"caught": exc.data}
        return {}

    return app


def run_caught(record: type, fmt: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = caught_app(record).run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_dataclass_in_the_data_of_a_caught_exit_is_redacted(fmt: str) -> None:
    # The success envelope is not redacted with the record's secrets as an error is, so
    # a dataclass in a caught Exit's data, nested ones too, is redacted on the record path
    status, out, err = run_caught(Holding, fmt)
    assert status == 0
    # Not even the prefix a secret-named field's high-entropy mask shows
    assert SECRET[:8] not in out + err
    if fmt == "json":
        caught = json.loads(out)["data"]["caught"]
        assert caught["held"]["note"] == "seen [REDACTED]"
        assert caught["nested"] == [{"again": caught["held"]}]
        assert caught["clean"]["note"] == "ann"
    else:
        assert "caught.held.note: seen [REDACTED]" in out
        assert "caught.clean.note: ann" in out


def raising(build: Callable[[str], object]) -> type:
    """A record whose ``__post_init__`` raises an Exit with ``build(api_token)`` as data"""

    @dataclass(frozen=True, slots=True)
    class Raising:
        user: str
        api_token: str

        def __post_init__(self) -> None:
            raise Exit.CONFLICT("revoked", code="TOKEN_REVOKED", data=build(self.api_token))

    return Raising


@dataclass(slots=True)
class Loop:
    note: str
    items: list[object]


def looped(text: str) -> object:
    loop = Loop(f"seen {text}", [])
    loop.items.append(loop)
    return {"loop": loop}


@dataclass(frozen=True, slots=True)
class Tagged:
    note: str
    tags: set[str]


def tagged(text: str) -> object:
    return {"tagged": Tagged(f"seen {text}", {text})}


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize("build", [looped, tagged])
def test_a_caught_exits_dataclass_holding_a_secret_is_refused_as_a_clean_one(
    build: Callable[[str], object], fmt: str
) -> None:
    # Redacted, a dataclass that holds itself is still a cycle (#631) and its set still a
    # set (#641): the strict serializer refuses it as it does the clean one
    status, out, err = run_caught(raising(build), fmt)
    clean_status, clean_out, clean_err = run_caught(raising(lambda _: build("ann")), fmt)
    assert SECRET not in out + err
    assert status == clean_status != 0
    if fmt == "json":
        error = json.loads(out)["error"]
        assert error["code"] == json.loads(clean_out)["error"]["code"]
    else:
        assert err.split(":")[:2] == clean_err.split(":")[:2]


@dataclass(frozen=True, slots=True)
class Haunted:
    """A dataclass whose field read raises"""

    note: str

    def __getattribute__(self, name: str) -> object:
        if name == "note":
            raise RuntimeError("haunted")
        return object.__getattribute__(self, name)


def test_a_caught_exits_dataclass_whose_field_read_raises_is_written_redacted() -> None:
    # Its fields can't be told, so it is written as [REDACTED], never read again
    status, out, err = run_caught(raising(lambda text: {"haunted": Haunted(text)}), "json")
    assert status == 0
    assert SECRET not in out + err
    assert json.loads(out)["data"] == {"caught": {"haunted": "[REDACTED]"}}


@dataclass(frozen=True, slots=True)
class Kept:
    user: str
    note: str


def test_redacted_with_sets_keeps_a_dataclass_of_its_type() -> None:
    # For a value not yet serialized: rebuilt with its fields redacted, never through its
    # __init__; one with nothing to hide is left as it is
    clean = Kept("ann", "fine")
    shown = redacted([Kept("ann", f"seen {SECRET}"), clean], replacer({SECRET}), sets=True)
    assert shown == [Kept("ann", "seen [REDACTED]"), clean]
    assert isinstance(shown, list) and shown[1] is clean


@dataclass(frozen=True, slots=True)
class Chained:
    note: str
    child: object


def chained(text: str) -> object:
    node: object = "clean leaf"
    for _ in range(MAX_OUTPUT_DEPTH - 50):
        node = Chained("n", node)
    return {"deep": node}


def test_a_caught_exits_deep_clean_dataclass_chain_is_written_as_on_main() -> None:
    # The redaction walk takes no more frames per dataclass than the serializer does, so
    # a chain the serializer writes is never a RecursionError there
    status, out, err = run_caught(raising(chained), "json")
    assert status == 0, err
    assert json.loads(out)["data"]["caught"]["deep"]["note"] == "n"


def too_deep(text: str) -> object:
    node: object = f"seen {text}"
    for _ in range(5_000):
        node = Chained("n", node)
    return {"deep": node}


def test_a_caught_exits_dataclass_chain_too_deep_to_write_is_refused() -> None:
    # The walk's depth limit is checked before a dataclass is entered too (#691), so a
    # chain deeper than treaty writes is refused, never a RecursionError
    status, out, err = run_caught(raising(too_deep), "json")
    assert status != 0
    assert "HANDLER_CRASHED" not in out + err
    assert SECRET not in out + err


def listed(text: str) -> object:
    items: list[object] = [f"seen {text}"]
    items.append(items)
    return {"items": items}


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_list_that_holds_itself_and_a_secret_is_refused_as_a_clean_one(fmt: str) -> None:
    # Left a cycle where the redaction walk meets it again, never [CYCLE] (#631)
    status, out, err = run_caught(raising(listed), fmt)
    clean_status, _, _ = run_caught(raising(lambda _: listed("ann")), fmt)
    assert SECRET not in out + err
    assert "[CYCLE]" not in out + err
    assert status == clean_status != 0


class Spooked(type):
    """A metaclass whose attribute lookup raises: the dataclass check reads the class"""

    def __getattribute__(cls, name: str) -> object:
        raise RuntimeError("spooked")


class Ghost(metaclass=Spooked):
    pass


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_caught_exits_value_whose_type_cant_be_read_is_written_redacted(fmt: str) -> None:
    # Its type can't be told, so it is written as [REDACTED], as a dataclass whose field
    # read raises is, and the run is no HANDLER_CRASHED
    status, out, err = run_caught(raising(lambda _: {"ghost": Ghost()}), fmt)
    assert status == 0, err
    assert "HANDLER_CRASHED" not in out + err
    if fmt == "json":
        assert json.loads(out)["data"] == {"caught": {"ghost": "[REDACTED]"}}
    else:
        assert "caught.ghost: [REDACTED]" in out


def run_uncaught(record: type, fmt: str) -> tuple[int, str, str]:
    app = App("uncaught", version="1.0.0")

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=record)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        for _ in ctx.stdin_records:
            pass
        return {}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


@dataclass(frozen=True, slots=True)
class Haunting:
    user: str
    api_token: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("revoked", code="TOKEN_REVOKED", context={"ghost": Ghost()})


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_record_exits_context_value_whose_type_cant_be_read_is_unprintable(fmt: str) -> None:
    # In an error's context it is written as [UNPRINTABLE], as a value whose __class__
    # read raises is (#651), and the record's error is the one reported
    status, out, err = run_uncaught(Haunting, fmt)
    assert "HANDLER_CRASHED" not in out + err
    assert status != 0
    if fmt == "json":
        error = json.loads(out)["error"]
        assert error["code"] == "TOKEN_REVOKED"
        assert error["context"]["ghost"] == "[UNPRINTABLE]"
    else:
        assert "TOKEN_REVOKED" in err
        assert "[UNPRINTABLE]" in err


class Token:
    """A registered scalar that is no dataclass"""

    def __init__(self, text: str) -> None:
        self.text = text


class Model:
    """The base of an output adapter's model family"""

    def __init__(self, note: str) -> None:
        self.note = note


class Card(Model):
    pass


def serialize_token(token: Token) -> object:
    if token.text == "broken":
        raise RuntimeError("serialize= is broken")
    return f"badge:{token.text}"


def run_converted(build: Callable[[str], object], fmt: str) -> tuple[int, str, str]:
    """``run_caught`` of a record raising ``build(api_token)`` as data, in an app with
    ``Token`` registered as a scalar and ``Model`` as an output adapter"""
    app = caught_app(raising(build))
    app.scalar(Token, parse=Token, serialize=serialize_token)
    app.output_adapter(Model, schema=lambda _: {"type": "object"},
                       dump=lambda m: {"note": m.note})  # fmt: skip
    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


def converted(text: str) -> object:
    return {"badge": Token(f"seen {text}"), "card": Card(f"seen {text}")}


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize(
    ("text", "shown"), [(SECRET, "seen [REDACTED]"), ("ann", "seen ann")], ids=["secret", "clean"]
)
def test_a_scalar_and_an_adapter_value_in_a_caught_exits_data_are_redacted(
    text: str, shown: str, fmt: str
) -> None:
    # Serialized through the scalar's serialize= and the adapter's dump, then redacted; a
    # value with nothing to hide is written as it always was
    status, out, err = run_converted(lambda _: converted(text), fmt)
    assert status == 0, err
    assert SECRET not in out + err
    if fmt == "json":
        caught = json.loads(out)["data"]["caught"]
        assert caught == {"badge": f"badge:{shown}", "card": {"note": shown}}
    else:
        assert f"caught.badge: badge:{shown}" in out
        assert f"caught.card.note: {shown}" in out


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_caught_exits_scalar_whose_serialize_raises_is_answered_as_a_clean_one(
    fmt: str,
) -> None:
    # Its serialize= raising doesn't crash the run: the value is left for the run's own
    # serialization, which answers as it does for one that holds no secret
    def build(text: str) -> object:
        return {"broken": Token("broken"), "card": Card(f"seen {text}")}

    status, out, err = run_converted(build, fmt)
    clean_status, clean_out, clean_err = run_converted(lambda _: build("ann"), fmt)
    assert SECRET not in out + err
    assert status == clean_status != 0
    if fmt == "json":
        error = json.loads(out)["error"]
        assert error["code"] == json.loads(clean_out)["error"]["code"]
    else:
        assert err.split(":")[:2] == clean_err.split(":")[:2]


class Hiding(Path):
    """A path whose ``__str__`` hides its text, which a relative one is still written by"""

    def __str__(self) -> str:
        return "elsewhere"


def paths(text: str) -> object:
    return {
        "absolute": Path("/tmp") / text / "notes",
        "relative": [Path(text) / "notes"],
        "hiding": Hiding(text),
    }


@pytest.mark.parametrize("fmt", ["json", "plain"])
@pytest.mark.parametrize(
    ("text", "shown"), [(SECRET, "[REDACTED]"), ("ann", "ann")], ids=["secret", "clean"]
)
def test_a_path_in_a_caught_exits_data_is_redacted(text: str, shown: str, fmt: str) -> None:
    # Redacted by the text it is written as, a relative one still joined to the working
    # directory; one with nothing to hide is written as it always was
    status, out, err = run_caught(raising(lambda _: paths(text)), fmt)
    assert status == 0, err
    assert SECRET not in out + err
    cwd = Path.cwd()
    if fmt == "json":
        caught = json.loads(out)["data"]["caught"]
        assert caught == {
            "absolute": f"/tmp/{shown}/notes",
            "relative": [str(cwd / shown / "notes")],
            "hiding": str(cwd / shown),
        }
    else:
        assert f"caught.absolute: /tmp/{shown}/notes" in out
        assert str(cwd / shown / "notes") in out


def test_a_path_on_its_way_to_a_log_is_redacted_by_its_text() -> None:
    # A log layer's walk reads a path as the text it is printed as
    redact = replacer({SECRET})
    assert scrub("note", {"at": Path(f"/tmp/{SECRET}")}, redact) == {"at": "/tmp/[REDACTED]"}
    clean = Path("/tmp/ann")
    assert scrub("note", clean, redact) is clean


class Unreadable(Path):
    """A path whose text can't be read"""

    def __str__(self) -> str:
        raise RuntimeError("no text")


def test_a_path_whose_text_cant_be_read_is_redacted_whole() -> None:
    redact = replacer({SECRET})
    assert redacted({"at": Unreadable(f"/tmp/{SECRET}")}, redact, sets=True) == {"at": "[REDACTED]"}


def test_a_pure_path_with_a_secret_stays_a_path_the_serializer_refuses() -> None:
    # A clean one is refused, so one holding a secret is too, its text redacted
    shown = redacted(pathlib.PurePosixPath(f"/tmp/{SECRET}"), replacer({SECRET}), sets=True)
    assert isinstance(shown, pathlib.PurePath)
    assert not isinstance(shown, Path)
    assert str(shown) == "/tmp/[REDACTED]"


def test_a_pure_path_with_a_secret_keeps_its_flavour() -> None:
    # Refused under the name of the class a clean one is refused under
    shown = redacted(pathlib.PureWindowsPath(f"C:/{SECRET}"), replacer({SECRET}), sets=True)
    assert type(shown) is pathlib.PureWindowsPath
    assert str(shown) == "C:\\[REDACTED]"


class Agreeing(str):
    """A text that says it equals anything"""

    def __eq__(self, other: object) -> bool:
        return True

    __hash__ = str.__hash__


class Agreeable(Path):
    """A path whose text says it equals its redacted form"""

    def __str__(self) -> str:
        return Agreeing(super().__str__())


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_path_whose_text_says_it_equals_anything_is_still_redacted(fmt: str) -> None:
    # Told kept by str's own comparison, not the text's __eq__, as _kept tells a string
    status, out, err = run_caught(raising(lambda _: {"at": Agreeable(f"/tmp/{SECRET}")}), fmt)
    assert status == 0, err
    assert SECRET not in out + err


class Sly:
    """A value whose ``__class__`` read raises, so ``isinstance`` on it raises too"""

    def __getattribute__(self, name: str) -> object:
        if name == "__class__":
            raise RuntimeError("sly")
        return object.__getattribute__(self, name)


@dataclass(frozen=True, slots=True)
class Unsecret:
    """A record with no secret-named field, whose Exit's data is never redacted"""

    user: str

    def __post_init__(self) -> None:
        raise Exit.CONFLICT("revoked", code="TOKEN_REVOKED", data={"sly": Sly()})


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_caught_exits_value_whose_class_read_raises_is_answered_as_unredacted(fmt: str) -> None:
    # The redaction walk leaves it as it is: the run answers it as it does the same value
    # with no secret to redact, never with an error raised in the walk
    status, out, err = run_caught(raising(lambda _: {"sly": Sly()}), fmt)
    clean_out, clean_err = io.StringIO(), io.StringIO()
    clean_status = caught_app(Unsecret).run(
        ["count", "--format", fmt],
        stdin=io.StringIO(json.dumps({"user": "ann"}) + "\n"),
        stdout=clean_out,
        stderr=clean_err,
        env={},
        isatty=False,
    )
    assert status == clean_status
    assert err == clean_err.getvalue()
    if fmt == "json":
        assert json.loads(out)["error"] == json.loads(clean_out.getvalue())["error"]


def run_picked(fmt: str) -> tuple[int, str, str]:
    """A record raising an Exit whose data holds a ``Sly`` beside a secret, caught by a
    handler that returns the secret's entry alone"""
    app = App("picked", version="1.0.0")
    record = raising(lambda text: {"sly": Sly(), "note": f"seen {text}"})

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=record)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            for _ in ctx.stdin_records:
                pass
        except CliExit as exc:
            assert isinstance(exc.data, dict)
            return {"note": exc.data["note"]}
        return {}

    out, err = io.StringIO(), io.StringIO()
    stdin = json.dumps({"user": "ann", "api_token": SECRET}) + "\n"
    status = app.run(
        ["count", "--format", fmt],
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_caught_exits_data_beside_a_value_whose_class_read_raises_is_redacted(fmt: str) -> None:
    # The handler gets the Exit, its other values redacted
    status, out, err = run_picked(fmt)
    assert status == 0, err
    assert SECRET not in out + err
    if fmt == "json":
        assert json.loads(out)["data"] == {"note": "seen [REDACTED]"}
    else:
        assert "note: seen [REDACTED]" in out


@pytest.mark.parametrize("cut", [True, False])
@pytest.mark.parametrize("serial", [None, lambda v: v], ids=["plain", "serial"])
def test_redacted_leaves_a_value_whose_class_read_raises_as_it_is(
    cut: bool, serial: Callable[[object], object] | None
) -> None:
    sly = Sly()
    shown = redacted(
        {"sly": sly, "note": f"seen {SECRET}"}, replacer({SECRET}), cut=cut, serial=serial
    )
    assert isinstance(shown, dict)
    assert shown["sly"] is sly
    assert shown["note"] == "seen [REDACTED]"


def run_keyed(**raised: Callable[[str], dict[object, object]]) -> tuple[int, str, str]:
    """A record raising an Exit whose ``data`` or ``context`` holds a ``Sly``, caught by a
    handler that returns the data's ``note`` entry, if any"""
    app = App("keyed", version="1.0.0")

    @dataclass(frozen=True, slots=True)
    class Keyed:
        user: str
        api_token: str

        def __post_init__(self) -> None:
            built = {name: make(self.api_token) for name, make in raised.items()}
            raise Exit.CONFLICT("revoked", code="TOKEN_REVOKED", **built)  # type: ignore[arg-type]

    @app.command("count", description="Count logins", danger_level="safe",
                 exit_codes=("CONFLICT",), stdin_records=Keyed)  # fmt: skip
    def count(args: NoArgs, ctx: Ctx) -> dict[str, object]:
        try:
            for _ in ctx.stdin_records:
                pass
        except CliExit as exc:
            return {"note": exc.data["note"] if isinstance(exc.data, dict) else None}
        return {}

    out, err = io.StringIO(), io.StringIO()
    status = app.run(
        ["count", "--format", "json"],
        stdin=io.StringIO(json.dumps({"user": "ann", "api_token": SECRET}) + "\n"),
        stdout=out,
        stderr=err,
        env={},
        isatty=False,
    )
    return status, out.getvalue(), err.getvalue()


def test_a_caught_exits_data_keyed_by_a_value_whose_class_read_raises_is_redacted() -> None:
    # The key is left as it is, as a value is, and the handler gets the Exit
    status, out, err = run_keyed(data=lambda text: {Sly(): "x", "note": f"seen {text}"})
    assert status == 0, err
    assert SECRET not in out + err
    assert json.loads(out)["data"] == {"note": "seen [REDACTED]"}
    sly = Sly()
    shown = redacted({sly: "x"}, replacer({SECRET}), cut=False, sets=True)
    assert isinstance(shown, dict)
    assert list(shown) == [sly]


@pytest.mark.parametrize(
    "context",
    [lambda text: {"sly": Sly(), "note": text}, lambda text: {Sly(): "x", "note": text}],
    ids=["value", "key"],
)
def test_a_caught_exits_context_holding_a_value_whose_class_read_raises_is_scrubbed(
    context: Callable[[str], dict[object, object]],
) -> None:
    # The record's context is scrubbed with the value left as it is, so the handler gets
    # the Exit, as it does from a record with no secret field
    status, out, err = run_keyed(context=context)
    assert status == 0, err
    assert SECRET not in out + err
    assert json.loads(out)["data"] == {"note": None}
    sly = Sly()
    assert scrub_fields({"sly": sly})["sly"] is sly
    assert list(scrub_fields({sly: "x"})) == [sly]


class SlyText(str):
    """Text whose ``__class__`` read raises: ``isinstance(v, str)`` still holds without it"""

    __slots__ = ()

    def __getattribute__(self, name: str) -> object:
        if name == "__class__":
            raise RuntimeError("sly")
        return str.__getattribute__(self, name)


class SlyNumber(int):
    """A number whose ``__class__`` read raises"""

    __slots__ = ()

    def __getattribute__(self, name: str) -> object:
        if name == "__class__":
            raise RuntimeError("sly")
        return int.__getattribute__(self, name)


PIN_SECRET = "98765432"


@pytest.mark.parametrize("cut", [True, False])
def test_text_whose_class_read_raises_is_still_redacted(cut: bool) -> None:
    # Dispatched by its type, never left as it is with a secret in it (#743)
    hide = replacer({SECRET, PIN_SECRET})
    shown = redacted(
        {"note": SlyText(f"seen {SECRET}"), "pin": SlyNumber(PIN_SECRET)}, hide, cut=cut
    )
    assert shown == {"note": "seen [REDACTED]", "pin": "[REDACTED]"}
    scrubbed = scrub_fields({"note": SlyText(f"seen {SECRET}"), "pin": SlyNumber(PIN_SECRET)}, hide)
    assert scrubbed == {"note": "seen [REDACTED]", "pin": "[REDACTED]"}


def test_a_key_whose_class_read_raises_is_still_redacted() -> None:
    hide = replacer({SECRET})
    assert list(redacted({SlyText(SECRET): "x"}, hide, cut=False, sets=True)) == ["[REDACTED]"]
    assert list(scrub_fields({SlyText(SECRET): "x"}, hide)) == ["[REDACTED]"]
    # Judged by its name as any text key is
    assert scrub_fields({SlyText("api_token"): "hunter22"}) == {"api_token": "[REDACTED]"}


@pytest.mark.parametrize("fmt", ["json", "plain"])
def test_a_caught_exits_text_whose_class_read_raises_is_redacted(fmt: str) -> None:
    status, out, err = run_caught(raising(lambda text: {"note": SlyText(f"seen {text}")}), fmt)
    assert status == 0, err
    assert SECRET not in out + err
    if fmt == "json":
        assert json.loads(out)["data"]["caught"] == {"note": "seen [REDACTED]"}
    else:
        assert "caught.note: seen [REDACTED]" in out
