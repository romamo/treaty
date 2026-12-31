"""json_safe writes a set in one order on every run (#607): a set of strings iterates in
hash-seed order, so a clean set in an error context came out in a different order from run
to run, while a set that redaction touched came out sorted by its text. D-11 keeps set
arrays sorted in output."""

import io
import json
import os
import subprocess
import sys
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Exit, Flag
from treaty._envelope import json_safe
from treaty._prompt import InputRequired
from treaty._redact import redacted, replacer

TAGS = frozenset({"delta", "alpha", "echo", "charlie", "bravo", "foxtrot", "golf"})

PROBE = f"""
import json
from treaty._envelope import json_safe
tags = {sorted(TAGS)!r}
print(json.dumps(json_safe({{"tags": set(tags), "frozen": frozenset(tags)}})))
"""


def test_a_clean_set_comes_out_the_same_under_any_hash_seed() -> None:
    outputs = {
        subprocess.run(
            [sys.executable, "-c", PROBE],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outputs) == 1
    data = json.loads(outputs.pop())
    assert data["tags"] == data["frozen"] == sorted(TAGS)


TIED = """
import json
from treaty._envelope import json_safe
print(json.dumps(json_safe({"n": {5, "5"}, "t": {"[1]", (1,)}})))
"""


def test_items_of_one_text_come_out_the_same_under_any_hash_seed() -> None:
    outputs = {
        subprocess.run(
            [sys.executable, "-c", TIED],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            check=True,
        ).stdout
        for seed in range(16)
    }
    assert len(outputs) == 1
    assert json.loads(outputs.pop()) == {"n": [5, "5"], "t": ["[1]", [1]]}


def test_a_clean_set_and_a_redacted_set_come_out_in_the_same_order() -> None:
    values = {3, 1, 2, 10}
    assert json_safe(values) == [1, 10, 2, 3]  # sorted by text, as redaction sorts
    assert json_safe({"s": values}) == {"s": [1, 10, 2, 3]}


# Two secrets that sort apart against the clean items: "hunter2" between them, "zebra9"
# after both. Where [REDACTED] lands must not tell which one the set held
SECRETS = ("hunter2", "zebra9")
REDACT = replacer(SECRETS)


@pytest.mark.parametrize("secret", SECRETS)
def test_where_a_redacted_set_item_sorts_tells_nothing_of_the_secret(secret: str) -> None:
    shown = redacted(json_safe({"tags": {"alpha", "kilo", secret}}), REDACT)
    assert shown == {"tags": ["[REDACTED]", "alpha", "kilo"]}


@pytest.mark.parametrize("secret", SECRETS)
def test_an_object_whose_text_holds_a_secret_sorts_by_its_redacted_text(secret: str) -> None:
    class Named:
        def __str__(self) -> str:
            return secret

    shown = redacted(json_safe({"tags": {"alpha", "kilo", Named()}}), REDACT)
    assert shown == {"tags": ["[REDACTED]", "alpha", "kilo"]}


def test_a_str_subclass_item_sorts_by_its_own_characters_not_its_str() -> None:
    class Loud(str):
        __slots__ = ()

        def __str__(self) -> str:
            raise AssertionError("a set item's own __str__ ran")

    assert json_safe({Loud("kilo"), "alpha", 1.5}) == [1.5, "alpha", "kilo"]


@dataclass(frozen=True, slots=True)
class TagArgs:
    token: str = Flag(default="", secret=True, description="API token")


def tags(token: str) -> set[str]:
    return {"alpha", "kilo", token}


def tag_app() -> App:
    app = App("probe", version="1.0.0")

    @app.command("input", description="Input", danger_level="safe", exit_codes=())
    def input_(args: TagArgs, ctx: Ctx) -> dict[str, bool]:
        context = {"tags": tags(args.token)}
        raise InputRequired("NEEDS_ANSWER", "need", suggestion="answer", context=context)

    @app.command("arg", description="Arg", danger_level="safe", exit_codes=())
    def arg(args: TagArgs, ctx: Ctx) -> dict[str, bool]:
        raise Exit.ARG_ERROR("bad", context={"tags": tags(args.token)})

    @app.command("warn", description="Warn", danger_level="safe", exit_codes=())
    def warn(args: TagArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.warn("TAGS_SEEN", "tags were seen", tags=tags(args.token))
        return {}

    @app.command("log", description="Log", danger_level="safe", exit_codes=())
    def log(args: TagArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.log("tags", tags=tags(args.token))
        return {}

    return app


def shown_tags(command: str, secret: str) -> object:
    out, err = io.StringIO(), io.StringIO()
    tag_app().run(
        [command, "--token-from-env", "PROBE_TOKEN", "--verbose"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"PROBE_TOKEN": secret, "PROBE_AUDIT_LOG": "0"},
        isatty=False,
    )
    assert secret not in out.getvalue() and secret not in err.getvalue()
    if command == "log":
        (line,) = [json.loads(x) for x in err.getvalue().splitlines() if '"fields"' in x]
        return line["fields"]["tags"]
    envelope = json.loads(out.getvalue().splitlines()[-1])
    if command == "warn":
        (warning,) = envelope["warnings"]
        return warning["context"]["tags"]
    return envelope["error"]["context"]["tags"]


@pytest.mark.parametrize("command", ["input", "arg", "warn", "log"])
def test_a_context_set_holding_either_secret_comes_out_the_same(command: str) -> None:
    hunter, zebra = (shown_tags(command, secret) for secret in SECRETS)
    assert hunter == zebra == ["[REDACTED]", "alpha", "kilo"]
