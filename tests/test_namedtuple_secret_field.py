"""A namedtuple field named like a secret is masked on every log layer a mapping key of
that name is (#600): a ``ctx.log`` field, an ``Exit`` context's stderr lines, the
``--format ndjson`` warning line, and the audit log. It was made JSON first, a plain list
whose field names were gone, before the name-based scrub read it."""

import io
import json
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import pytest

from treaty import App, Ctx, Exit, Flag, NoArgs

Pair = namedtuple("Pair", ["token", "n"])
NT = namedtuple("NT", ["name", "password"])
Point = namedtuple("Point", ["x", "y"])


@dataclass(frozen=True, slots=True)
class Out:
    n: int


@dataclass(frozen=True)
class CredArgs:
    user: str = Flag(default="u", description="User")

    def __post_init__(self) -> None:
        # An argument a handler's arguments hold as a namedtuple
        object.__setattr__(self, "user", NT(self.user, "hunter2"))


class Unreadable:
    """An object whose ``__class__`` read raises (#642)"""

    @property  # type: ignore[misc]
    def __class__(self) -> type:  # type: ignore[override]
        raise RuntimeError("no class")


def probe_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("log", description="Log", danger_level="safe", exit_codes=())
    def log(args: NoArgs, ctx: Ctx) -> Out:
        ctx.log("seen", p=Pair("hunter2", 1), plain=Point("ok", 2), deep={"in": Pair("hunter2", 3)})
        return Out(1)

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.NOT_FOUND("gone", context={"p": Pair("hunter2", 1), "token": "hunter2"})

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: NoArgs, ctx: Ctx) -> Out:
        ctx.warn("NT", "w", nt=NT("b", "hunter2"), plain=Point("ok", 2))
        return Out(1)

    @app.command("bounds", description="Bounds", danger_level="safe", exit_codes=())
    def bounds(args: NoArgs, ctx: Ctx) -> Out:
        shared: object = Pair("hunter2", 1)
        for _ in range(40):  # reaches the namedtuple 2**40 times, with no cycle
            shared = [shared, shared]
        deep: object = Pair("hunter2", 1)
        for _ in range(5000):
            deep = [deep]
        cyclic: list[object] = [Pair("hunter2", 1)]
        cyclic.append(cyclic)
        ctx.log("bounded", shared=shared, deep=deep, cyclic=cyclic, odd=Unreadable())
        return Out(1)

    @app.command("creds", description="Creds", danger_level="safe", exit_codes=())
    def creds(args: CredArgs, ctx: Ctx) -> Out:
        return Out(1)

    return app


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[str, str]:
    out, err = io.StringIO(), io.StringIO()
    probe_app().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env or {}, isatty=False)
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize("fmt", ["json", "ndjson", "plain"])
def test_a_log_field_masks_a_namedtuple_field_named_like_a_secret(fmt: str) -> None:
    _, err = run(["log", "--format", fmt, "-vv"])
    assert "hunter2" not in err
    assert "seen" in err
    if fmt != "plain":
        [line] = [json.loads(line) for line in err.splitlines() if '"seen"' in line]
        # Still an array, only the secret-named item masked; one without any is as before
        assert line["fields"] == {
            "p": ["[REDACTED]", 1],
            "plain": ["ok", 2],
            "deep": {"in": ["[REDACTED]", 3]},
        }


def test_a_log_field_stays_bounded_and_written() -> None:
    # Shared, deep, and cyclic values are walked within the depth limit and node budget,
    # and an object whose __class__ read raises is written, not raised
    _, err = run(["bounds", "--format", "ndjson", "-vv"])
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines() if '"bounded"' in line]
    assert line["fields"]["odd"] == "[UNPRINTABLE]"
    assert line["fields"]["cyclic"] == [["[REDACTED]", 1], "[CYCLE]"]


def test_the_ndjson_error_line_masks_a_namedtuple_field_named_like_a_secret() -> None:
    _, err = run(["fail", "--format", "ndjson"])
    assert "hunter2" not in err
    [line] = [json.loads(line) for line in err.splitlines() if '"error"' in line]
    assert line["error"]["context"] == {"p": ["[REDACTED]", 1], "token": "[REDACTED]"}


def test_the_error_lines_on_stderr_mask_a_namedtuple_field_named_like_a_secret() -> None:
    _, err = run(["fail", "--format", "plain"])
    assert "hunter2" not in err
    assert "Gone" in err


def test_stdout_keeps_a_namedtuple_field_named_like_a_secret() -> None:
    # stdout is no log layer: it is not redacted by name (REQ-F-034)
    out, _ = run(["fail", "--format", "json"])
    assert json.loads(out)["error"]["context"] == {"p": ["hunter2", 1], "token": "hunter2"}
    out, _ = run(["warn", "--format", "json"])
    assert json.loads(out)["warnings"][0]["context"] == {"nt": ["b", "hunter2"], "plain": ["ok", 2]}


def test_the_ndjson_warning_line_masks_a_namedtuple_field_named_like_a_secret() -> None:
    _, err = run(["warn", "--format", "ndjson"])
    assert "hunter2" not in err
    [warning] = [json.loads(line) for line in err.splitlines()]
    assert warning == {
        "code": "NT",
        "message": "w",
        "context": {"nt": ["b", "[REDACTED]"], "plain": ["ok", 2]},
    }


class Disguised(str):
    """A key whose own ``__str__`` hides the secret name ``json.dumps`` writes (#707)"""

    def __str__(self) -> str:
        return "label"


def test_a_log_field_masks_by_name_inside_any_mapping() -> None:
    # A mappingproxy is walked as a dict is: json_safe writes it as one
    app = App("probe", version="1.0.0")

    @app.command("log", description="Log", danger_level="safe", exit_codes=())
    def log(args: NoArgs, ctx: Ctx) -> Out:
        ctx.log(
            "seen",
            outer={"in": MappingProxyType({"token": "hunter2"})},
            nt=MappingProxyType({"p": Pair("hunter2", 1)}),
            hidden=MappingProxyType({Disguised("token"): "hunter2"}),
        )
        return Out(1)

    out, err = io.StringIO(), io.StringIO()
    argv = ["log", "--format", "ndjson", "-vv"]
    app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    assert "hunter2" not in err.getvalue()
    [line] = [json.loads(line) for line in err.getvalue().splitlines() if '"seen"' in line]
    assert line["fields"]["nt"] == {"p": ["[REDACTED]", 1]}


Code = namedtuple("Code", ["token"])


def test_a_registered_scalar_namedtuple_is_left_to_its_serialize() -> None:
    # Its serialize= writes it, as on stdout: never handed a [REDACTED] item it may
    # refuse, which turned the Exit into a crash
    app = App("probe", version="1.0.0")
    app.scalar(Code, parse=Code, serialize=lambda c: str(int(c.token) * 2))

    @app.command("fail", description="Fail", danger_level="safe", exit_codes=("NOT_FOUND",))
    def fail(args: NoArgs, ctx: Ctx) -> Out:
        raise Exit.NOT_FOUND("gone", context={"c": Code("21")})

    out, err = io.StringIO(), io.StringIO()
    argv = ["fail", "--format", "ndjson"]
    code = app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}, isatty=False)
    [line] = [json.loads(line) for line in err.getvalue().splitlines() if '"error"' in line]
    assert (code, line["error"]["code"], line["error"]["context"]) == (5, "NOT_FOUND", {"c": "42"})


def test_the_audit_entry_masks_a_namedtuple_field_named_like_a_secret(tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    run(["creds"], env={"PROBE_AUDIT_LOG": str(log)})
    assert "hunter2" not in log.read_text()
    assert json.loads(log.read_text())["args"]["user"] == ["u", "[REDACTED]"]
