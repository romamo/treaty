"""A secret argument or setting holding a registered scalar whose ``serialize=`` raises is
still redacted, and the run doesn't crash (#786): learning the secret's spellings walked
the scalar into its serialized form with no user-code boundary, so the error escaped
``app.run`` as a traceback. A raising ``serialize=`` now leaves the value walked as plain
values instead, its whole ``str`` and ``repr`` still spellings."""

import io
import json
from dataclasses import dataclass, field

from treaty import App, Ctx, Flag

TEXT = "sk_live_abcdef"


class Token:
    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:
        return f"Token({self.text!r})"


def _broken(value: Token) -> str:
    raise RuntimeError("serialize broke")


@dataclass(frozen=True, slots=True)
class Box:
    items: list[object] = field(default_factory=list)


def _boxed(text: str) -> Box:
    return Box([Token(text)])


def _app(refuse: bool) -> App:
    @dataclass(frozen=True)
    class Settings:
        vault: Box = Flag(default=Box(), description="A vault", secret=True)

        def __post_init__(self) -> None:
            if refuse:
                raise ValueError(f"refused {self.vault!r}")

    @dataclass(frozen=True, slots=True)
    class Args:
        box: Box = Flag(default=Box(), description="A box", secret=True)

    app = App("probe", version="1.0.0", settings=Settings)
    app.scalar(Token, parse=Token, serialize=_broken)
    app.scalar(Box, parse=_boxed)

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: Args, ctx: Ctx, settings: Settings) -> dict[str, bool]:
        ctx.warn("SEEN", f"saw {args.box!r} {settings.vault!r}")
        return {"ok": True}

    return app


def _run(env: dict[str, str], *argv: str, refuse: bool = False) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = _app(refuse).run(
        ["go", *argv, "--format", "json"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"PROBE_AUDIT_LOG": "0", **env},
        isatty=False,
    )
    assert TEXT not in out.getvalue() and TEXT not in err.getvalue()
    return code, out.getvalue(), err.getvalue()


def _said(env: dict[str, str], *argv: str) -> str:
    code, out, err = _run(env, *argv)
    assert code == 0, (out, err)
    warnings = json.loads(out)["warnings"]
    assert [w["code"] for w in warnings] == ["SEEN"]
    return str(warnings[0]["message"])


def test_a_secret_argument_whose_scalar_serialize_raises_is_still_redacted() -> None:
    said = _said({"BOX": TEXT}, "--box-from-env", "BOX")
    assert said == "saw [REDACTED] Box(items=[])"


def test_a_secret_setting_whose_scalar_serialize_raises_is_still_redacted() -> None:
    assert _said({"PROBE_VAULT": TEXT}) == "saw Box(items=[]) [REDACTED]"


def test_a_refused_secret_setting_whose_scalar_serialize_raises_is_still_redacted() -> None:
    # Settings a __post_init__ refuses: their error is redacted by the secret's spellings,
    # learned with the same boundary
    code, out, err = _run({"PROBE_VAULT": TEXT}, refuse=True)
    assert code != 0, (out, err)
    assert "refused [REDACTED]" in json.loads(out)["error"]["message"]
