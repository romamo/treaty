"""A secret value JSON can't hold, such as a deque or a mappingproxy, still has its other
spellings redacted, and the run writes its envelope (#788)"""

import io
import json
import types
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from treaty import App, Ctx, Flag

SECRET = "tok-9f8e7d6c5b4a"


class Vault:
    """A scalar whose parser hands back a container JSON can't hold"""


@dataclass(frozen=True, slots=True)
class VaultArgs:
    key: Vault | None = Flag(default=None, secret=True, description="The vault key")


def run(parse: Callable[[str], object]) -> tuple[str, str]:
    app = App("vault", version="1.0.0")
    app.scalar(Vault, parse=parse)

    @app.command("open", description="Open", danger_level="safe", exit_codes=())
    def open_vault(args: VaultArgs, ctx: Ctx) -> dict[str, bool]:
        ctx.warn("KEY_SEEN", f"opened with {args.key}")
        return {"ok": True}

    out, err = io.StringIO(), io.StringIO()
    app.run(
        ["open", "--key-from-env", "VAULT_KEY"],
        stdin=io.StringIO(""),
        stdout=out,
        stderr=err,
        env={"VAULT_KEY": SECRET},
        isatty=False,
    )
    return out.getvalue(), err.getvalue()


@pytest.mark.parametrize(
    "parse",
    [lambda raw: deque([raw]), lambda raw: types.MappingProxyType({"key": raw})],
    ids=["deque", "mappingproxy"],
)
def test_an_unconvertible_secret_is_redacted_and_the_envelope_written(
    parse: Callable[[str], object],
) -> None:
    out, err = run(parse)
    assert SECRET not in out + err
    envelope = json.loads(out)
    assert envelope["data"] == {"ok": True}
    assert envelope["warnings"][0]["message"] == "opened with [REDACTED]"
