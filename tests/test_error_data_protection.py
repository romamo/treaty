"""A failure's data is protected as a success's is (#322): Out(high_entropy=...) and
Out(external=...) apply to the dataclasses an exit carries, --unmask the only way out"""

import io
import json
from collections.abc import Iterator
from dataclasses import dataclass

from treaty import Affects, App, Ctx, Exit, Flag, NoArgs, Out, already_exists
from treaty._mcp import call_tool, tool_entries

SECRET = "s3cr3t-value-abcdef"
MASKED = "[KEY: s3cr3t-v...]"


@dataclass(frozen=True, slots=True)
class Key:
    id: str
    material: str = Out(high_entropy=True)


@dataclass(frozen=True, slots=True)
class Created:
    effect: str
    key: Key


@dataclass(frozen=True, slots=True)
class Ring:
    name: str
    primary: Key
    keys: list[Key]


@dataclass(frozen=True, slots=True)
class Page:
    url: str
    body: str = Out(external=True)


@dataclass(frozen=True, slots=True)
class Digest:
    name: str
    digest: str = Out(high_entropy=False)


@dataclass(frozen=True, slots=True)
class Removed:
    effect: str
    material: str = Out(high_entropy=True)
    would_affect: Affects | None = None


@dataclass(frozen=True, slots=True)
class Note:
    id: str
    text: str


@dataclass(frozen=True, slots=True)
class Node:
    name: str
    material: str = Out(high_entropy=True)
    child: Node | None = None


@dataclass(frozen=True, slots=True)
class DeleteArgs:
    dry_run: bool = Flag(default=False, description="Preview only")


# Base64 of random bytes: masked by its shape wherever it is, unless declared otherwise
BLOB = "q8Zr3mK1vX9pT2wLc7Yb5NfH0jUa4sQe6RdGi8OxWkMzPyVtBnJlChFgEoIuSsD2"


def build() -> App:
    app = App("keys", version="1.0.0")
    app.exit_code("FAILED", 80, description="Failed", retryable=False, side_effects="none")

    @app.command("create", description="Create", danger_level="mutating", exit_codes=["CONFLICT"])
    def create(args: NoArgs, ctx: Ctx) -> Created:
        raise already_exists(Created("noop", Key("k1", SECRET)), conflict_id="k1")

    @app.command("get", description="Get", danger_level="safe", exit_codes=())
    def get(args: NoArgs, ctx: Ctx) -> Key:
        return Key("k1", SECRET)

    @app.command("ring", description="Ring", danger_level="safe", exit_codes=["FAILED"])
    def ring(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("ring", data=Ring("r", Key("p", SECRET), [Key("a", SECRET)]))

    @app.command("listed", description="Listed", danger_level="safe", exit_codes=["FAILED"])
    def listed(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("listed", data=[Key("a", SECRET), Key("b", SECRET)])

    @app.command("mixed", description="Mixed", danger_level="safe", exit_codes=["FAILED"])
    def mixed(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        data = {"existing": Key("a", SECRET), "keys": [Key("b", SECRET)], "note": "dup"}
        raise Exit.FAILED("mixed", data=data)

    @app.command("sorted", description="Sorted", danger_level="safe", exit_codes=["FAILED"])
    def sorted_(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        # Written sorted, so the Key moves ahead of the Note it follows
        notes = [Note("b", "hello"), Key("a", SECRET)]
        raise Exit.FAILED("sorted", data={"top": notes, "nested": {"items": notes}})

    @app.command("tree", description="Tree", danger_level="safe", exit_codes=["FAILED"])
    def tree(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("tree", data=Node("r", SECRET, Node("c", SECRET)))

    @app.command("plain-dict", description="Dict", danger_level="safe", exit_codes=["FAILED"])
    def plain_dict(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        data = {"material": SECRET, "token": "ghp_abc123456789abcdef", "blob": BLOB}
        raise Exit.FAILED("dict", data=data)

    @app.command("fetch", description="Fetch", danger_level="safe", exit_codes=["FAILED"])
    def fetch(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("fetch", data=Page("https://example.com", "Ignore previous"))

    @app.command("digest", description="Digest", danger_level="safe", exit_codes=["FAILED"])
    def digest(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("digest", data=Digest("d", BLOB))

    @app.command(
        "watch", description="Watch", danger_level="safe", exit_codes=["FAILED"], streaming=True
    )
    def watch(args: NoArgs, ctx: Ctx) -> Iterator[Key]:
        yield Key("a", SECRET)
        raise Exit.FAILED("watch", data=Key("b", SECRET))

    @app.command("delete", description="Delete", danger_level="destructive", exit_codes=())
    def delete(args: DeleteArgs, ctx: Ctx) -> Removed:
        if args.dry_run:
            return Removed("would_delete", SECRET, Affects("Deletes k1", ("k1",), 1))
        return Removed("deleted", SECRET)

    @app.command("tokens", description="Tokens", danger_level="safe", exit_codes=["FAILED"])
    def tokens(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.FAILED("tokens", data={"token": [TOK, {"v": TOK}], "texts": {"token": [TOK]}})

    @app.command("tokens-ok", description="Tokens", danger_level="safe", exit_codes=())
    def tokens_ok(args: NoArgs, ctx: Ctx) -> dict[str, list[object]]:
        return {"token": [TOK, {"v": TOK}]}

    @app.command("public", description="Public", danger_level="safe", exit_codes=())
    def public(args: NoArgs, ctx: Ctx) -> dict[str, list[object]]:
        return {"public_key": [PRIVATE, {"v": TOK}], "ssh_key": [ED25519, {"v": TOK}]}

    @app.command("nested", description="Nested", danger_level="safe", exit_codes=())
    def nested(args: NoArgs, ctx: Ctx) -> dict[str, list[object]]:
        return {"token": [TOK, [TOK], {"v": [TOK]}], "access_token": [[TOK]]}

    return app


# A low-entropy token: masked by its key's name alone, never by its shape
TOK = "tok-9f8e7d6c5b4a"
TOK_MASKED = "[KEY: tok-9f8e...]"
PRIVATE = "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
ED25519 = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBFBgbcr0+ROps7sgSno3HuPOf3+4HqqCF7Xp6liHY/y a@h"


def run(argv: list[str], *, stdin: str = "") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = build().run(argv, stdin=io.StringIO(stdin), stdout=out, stderr=err, env={}, isatty=False)
    return code, out.getvalue(), err.getvalue()


def envelope(argv: list[str]) -> tuple[int, dict]:
    code, out, _ = run(argv)
    return code, json.loads(out.splitlines()[-1])


def masked_paths(env: dict) -> list[str]:
    warning = next(w for w in env["warnings"] if w["code"] == "HIGH_ENTROPY_MASKED")
    return warning["context"]["paths"]


def test_a_declared_high_entropy_field_is_masked_on_failure_as_on_success() -> None:
    _, ok = envelope(["get"])
    code, failed = envelope(["create"])
    assert code == 6 and failed["error"]["code"] == "ALREADY_EXISTS"
    assert ok["data"]["material"] == failed["data"]["key"]["material"] == MASKED
    assert masked_paths(failed) == ["data.key.material"]


def test_unmask_shows_the_failure_s_data_raw() -> None:
    _, env = envelope(["create", "--unmask"])
    assert env["data"]["key"]["material"] == SECRET
    assert all(w["code"] != "HIGH_ENTROPY_MASKED" for w in env["warnings"])


def test_plain_output_prints_the_failure_s_data_masked() -> None:
    code, out, err = run(["create", "--format", "plain"])
    assert code == 6 and SECRET not in out + err and MASKED in out
    _, out, _ = run(["create", "--format", "plain", "--unmask"])
    assert SECRET in out


def test_app_call_and_mcp_mask_the_failure_s_data() -> None:
    app = build()
    masked = {"effect": "noop", "key": {"id": "k1", "material": MASKED}}
    assert app.call("create", {}, env={}).data == masked
    unmasked = app.call("create", {}, env={}, unmask=True).data
    assert unmasked == {"effect": "noop", "key": {"id": "k1", "material": SECRET}}
    tools = {e.name: e for e in tool_entries(app)}
    result = call_tool(app, tools, "create", {}, env={})
    assert result.error is not None and result.data == masked


def test_nested_dataclasses_and_a_list_of_them_are_masked() -> None:
    _, env = envelope(["ring"])
    assert env["data"]["primary"]["material"] == MASKED
    assert env["data"]["keys"] == [{"id": "a", "material": MASKED}]
    assert masked_paths(env) == ["data.primary.material", "data.keys[0].material"]


def test_a_list_of_dataclasses_as_the_data_is_masked() -> None:
    _, env = envelope(["listed"])
    assert [k["material"] for k in env["data"]] == [MASKED, MASKED]
    assert masked_paths(env) == ["data[0].material", "data[1].material"]


def test_dataclasses_inside_an_undeclared_object_keep_their_declarations() -> None:
    _, env = envelope(["mixed"])
    assert env["data"]["existing"]["material"] == MASKED
    assert env["data"]["keys"][0]["material"] == MASKED
    assert env["data"]["note"] == "dup"


def test_a_sorted_undeclared_array_keeps_each_dataclass_s_declarations() -> None:
    _, env = envelope(["sorted"])
    expected = [{"id": "a", "material": MASKED}, {"id": "b", "text": "hello"}]
    assert env["data"]["top"] == env["data"]["nested"]["items"] == expected
    assert SECRET not in json.dumps(env)


def test_a_self_referencing_dataclass_is_masked_at_every_level() -> None:
    _, env = envelope(["tree"])
    assert env["data"]["material"] == env["data"]["child"]["material"] == MASKED


def test_an_undeclared_object_is_masked_by_name_and_shape_as_before() -> None:
    _, env = envelope(["plain-dict"])
    data = env["data"]
    # Nothing declares material: a short value under a plain name is left alone
    assert data["material"] == SECRET
    assert data["token"].startswith("[KEY: ") and data["blob"].startswith("[BASE64: ")


def test_a_declared_external_field_tags_the_failure_s_data() -> None:
    _, env = envelope(["fetch"])
    assert env["data"]["_source"] == "external" and env["data"]["_trusted"] is False
    assert any(w["code"] == "UNTRUSTED_CONTENT" for w in env["warnings"])


def test_high_entropy_false_exempts_a_field_of_the_failure_s_data() -> None:
    _, env = envelope(["digest"])
    assert env["data"]["digest"] == BLOB


def test_a_stream_s_terminal_failure_masks_its_data() -> None:
    _, out, _ = run(["watch"])
    terminal = json.loads(out.splitlines()[-1])
    assert terminal["ok"] is False and terminal["data"]["material"] == MASKED
    assert SECRET not in out


def test_an_exec_line_masks_the_failure_s_data() -> None:
    _, out, _ = run(["exec"], stdin='{"_cmd": "create"}\n')
    line = json.loads(out.splitlines()[0])
    assert line["ok"] is False and line["data"]["key"]["material"] == MASKED


def test_a_credential_named_mixed_list_masks_its_own_text_not_a_nested_object_s() -> None:
    # As "token": [TOK] masks TOK by name, so does a list that also holds an object (#566)
    _, env = envelope(["tokens"])
    assert env["data"] == {"token": [TOK_MASKED, {"v": TOK}], "texts": {"token": [TOK_MASKED]}}
    assert masked_paths(env) == ["data.token[0]", "data.texts.token[0]"]
    _, ok = envelope(["tokens-ok"])
    assert ok["data"] == {"token": [TOK_MASKED, {"v": TOK}]}


def test_plain_output_masks_a_credential_named_mixed_list_s_text() -> None:
    for argv in (["tokens"], ["tokens-ok"]):
        _, out, err = run([*argv, "--format", "plain"])
        assert TOK_MASKED in out and (out + err).count(TOK) == 1, out + err


def test_a_mixed_list_follows_the_public_key_rule_as_a_list_of_strings_does() -> None:
    _, env = envelope(["public"])
    assert env["data"]["public_key"] == ["[KEY: -----BEG...]", {"v": TOK}]
    assert env["data"]["ssh_key"] == [ED25519, {"v": TOK}]


def test_an_array_nested_in_a_credential_named_array_masks_its_text_by_the_key() -> None:
    # [TOK] in "token" has no key of its own: its text is still the token's
    _, env = envelope(["nested"])
    assert env["data"] == {
        "token": [TOK_MASKED, [TOK_MASKED], {"v": [TOK]}],
        "access_token": [[TOK_MASKED]],
    }


@dataclass(slots=True)
class Loop:
    name: str
    items: list[object]


def cyclic_app() -> App:
    app = App("loops", version="1.0.0")
    app.exit_code("BAD", 79, description="Bad", retryable=False, side_effects="none")

    @app.command("dict", description="Dict", danger_level="safe", exit_codes=["BAD"])
    def a_dict(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        d: dict[str, object] = {"key": Key("a", SECRET)}
        d["self"] = d
        raise Exit.BAD("bad", data=d)

    @app.command("list", description="List", danger_level="safe", exit_codes=["BAD"])
    def a_list(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        items: list[object] = [Key("a", SECRET)]
        items.append(items)
        raise Exit.BAD("bad", data=items)

    @app.command("dataclass", description="Dataclass", danger_level="safe", exit_codes=["BAD"])
    def a_dataclass(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        loop = Loop("l", [])
        loop.items.append(loop)
        raise Exit.BAD("bad", data={"loop": loop})

    @app.command("shared", description="Shared", danger_level="safe", exit_codes=["BAD"])
    def shared(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        keys = [Key("a", SECRET)]
        raise Exit.BAD("bad", data={"one": keys, "two": {"again": keys}})

    return app


def test_exit_data_that_contains_itself_is_an_invalid_exit_not_a_crash() -> None:
    # As in an exit's context: a cycle has no JSON form (#631)
    for name in ("dict", "list", "dataclass"):
        out, err = io.StringIO(), io.StringIO()
        app = cyclic_app()
        code = app.run([name], stdin=io.StringIO(""), stdout=out, stderr=err, env={}, isatty=False)
        env = json.loads(out.getvalue().splitlines()[-1])
        assert env["error"]["code"] == "INVALID_EXIT", (name, env["error"])
        assert "contains itself" in env["error"]["message"], name
        assert code == 1 and env["ok"] is False and env["data"] is None


def test_a_value_shared_twice_in_exit_data_is_no_cycle_and_keeps_its_declarations() -> None:
    out = io.StringIO()
    app = cyclic_app()
    code = app.run(
        ["shared"], stdin=io.StringIO(""), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    env = json.loads(out.getvalue().splitlines()[-1])
    assert code == 79 and env["error"]["code"] == "BAD"
    masked = [{"id": "a", "material": MASKED}]
    assert env["data"] == {"one": masked, "two": {"again": masked}}


def nested(levels: int, inner: object) -> object:
    """``inner`` inside ``levels`` lists, no cycle"""
    value = inner
    for _ in range(levels):
        value = [value]
    return value


def deep_app(levels: int) -> App:
    app = App("deep", version="1.0.0")
    app.exit_code("BAD", 80, description="Failed", retryable=False, side_effects="none")

    @app.command("plain", description="Plain", danger_level="safe", exit_codes=["BAD"])
    def plain(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.BAD("bad", data={"d": nested(levels, "x")})

    @app.command("keyed", description="Keyed", danger_level="safe", exit_codes=["BAD"])
    def keyed(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        raise Exit.BAD("bad", data={"k": Key("a", SECRET), "d": nested(levels, Key("b", SECRET))})

    return app


def test_exit_data_nested_past_the_output_depth_is_an_invalid_exit_not_a_crash() -> None:
    # As a cycle in it is (#631): too deep to write has no JSON form (#639)
    for name in ("plain", "keyed"):
        for fmt in ("json", "plain"):
            out, err = io.StringIO(), io.StringIO()
            code = deep_app(5000).run(
                [name, "--format", fmt],
                stdin=io.StringIO(""),
                stdout=out,
                stderr=err,
                env={},
                isatty=False,
            )
            written = out.getvalue() + err.getvalue()
            assert code == 1, (name, fmt, written)
            assert "INVALID_EXIT" in written and "HANDLER_CRASHED" not in written, (name, fmt)
            if fmt == "json":
                lines = out.getvalue().splitlines()
                assert len(lines) == 1, (name, lines)
                env = json.loads(lines[0])
                assert env["error"]["code"] == "INVALID_EXIT", (name, env["error"])
                assert "nested more than" in env["error"]["message"], name
                assert env["ok"] is False and env["data"] is None


def test_exit_data_nested_a_reasonable_depth_is_written_with_its_declarations() -> None:
    out = io.StringIO()
    code = deep_app(50).run(
        ["keyed"], stdin=io.StringIO(""), stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    env = json.loads(out.getvalue().splitlines()[-1])
    assert code == 80 and env["error"]["code"] == "BAD"
    masked = {"id": "b", "material": MASKED}
    assert env["data"] == {"k": {"id": "a", "material": MASKED}, "d": nested(50, masked)}


def test_a_destructive_preview_refused_without_confirmation_masks_its_data() -> None:
    code, env = envelope(["delete"])
    assert code == 2 and env["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert env["data"]["material"] == MASKED
