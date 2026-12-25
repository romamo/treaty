import io
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest
from jsonschema import Draft7Validator
from referencing import Registry, Resource

from treaty import Affects, App, Arg, Ctx, Exit, Flag

WINDOWS = sys.platform == "win32"

ROOT = Path(__file__).resolve().parents[1]
SPEC_CHECKOUT = "cli-agent-ergonomics"


@dataclass(frozen=True, slots=True)
class SpecLookup:
    """Where the spec checkout was found, if anywhere, and every path looked at"""

    found: Path | None
    tried: tuple[Path, ...]


def _main_worktree(start: Path, env: Mapping[str, str]) -> Path | None:
    """The main checkout of the repository holding ``start``, which a linked worktree
    shares through its common git dir; None outside a repository or without git"""
    try:
        common = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            check=True,
            capture_output=True,
            encoding="utf-8",
            env=dict(env),
        ).stdout.strip()
    except FileNotFoundError, subprocess.CalledProcessError:
        return None
    return Path(common).parent


def find_spec_dir(start: Path, env: Mapping[str, str]) -> SpecLookup:
    """Find the spec checkout for the repository at ``start``: ``TREATY_SPEC_DIR`` when
    set, else the sibling of the main checkout (#518), else the sibling of ``start``"""
    if named := env.get("TREATY_SPEC_DIR"):
        path = Path(named)
        return SpecLookup(path if (path / "schemas").is_dir() else None, (path,))
    tried: list[Path] = []
    main = _main_worktree(start, env)
    if main is not None:
        tried.append(main.parent / SPEC_CHECKOUT)
    sibling = start.parent / SPEC_CHECKOUT
    if sibling not in tried:
        tried.append(sibling)
    found = next((path for path in tried if (path / "schemas").is_dir()), None)
    return SpecLookup(found, tuple(tried))


def spec_skip_reason(lookup: SpecLookup) -> str:
    tried = ", ".join(str(path) for path in lookup.tried)
    return f"spec schemas not found; tried {tried}; set TREATY_SPEC_DIR"


SPEC_LOOKUP = find_spec_dir(ROOT, os.environ)
# The spec checkout the conformance kit tests run: the one found, else the first path tried
SPEC_DIR = SPEC_LOOKUP.found or SPEC_LOOKUP.tried[0]


class CountedLines(io.StringIO):
    """A stream that counts the lines it is written that ``match``, for a handler to wait
    on the heartbeats it expects: a fixed sleep is outlasted by a loaded runner's timer
    slack, which delays every beat (#168)"""

    def __init__(self, match: Callable[[str], bool]) -> None:
        super().__init__()
        self._match = match
        self._seen = 0
        self._changed = threading.Condition()

    @property
    def seen(self) -> int:
        with self._changed:
            return self._seen

    def write(self, s: str) -> int:
        written = super().write(s)
        hits = sum(1 for line in s.splitlines() if self._match(line))
        if hits:
            with self._changed:
                self._seen += hits
                self._changed.notify_all()
        return written

    def wait_for(self, count: int, timeout: float = 10.0) -> None:
        """Block until ``count`` matching lines were written; fail after ``timeout`` s"""
        with self._changed:
            if not self._changed.wait_for(lambda: self._seen >= count, timeout):
                raise AssertionError(f"{self._seen} of {count} lines in {timeout} s")


needs_posix_signals = pytest.mark.skipif(
    WINDOWS, reason="Windows cannot deliver SIGINT or SIGTERM to a running process"
)
needs_posix_permissions = pytest.mark.skipif(
    WINDOWS, reason="chmod cannot make a directory unwritable on Windows"
)
needs_sh_launcher = pytest.mark.skipif(
    WINDOWS, reason="the conformance launcher is a /bin/sh script"
)


def spec_validator(name: str) -> Draft7Validator:
    if SPEC_LOOKUP.found is None:
        pytest.skip(spec_skip_reason(SPEC_LOOKUP))
    schemas = SPEC_LOOKUP.found / "schemas"
    registry: Registry = Registry()
    for path in schemas.glob("*.json"):
        contents = json.loads(path.read_text())
        registry = registry.with_resource(path.name, Resource.from_contents(contents))
    schema = json.loads((schemas / f"{name}.json").read_text())
    return Draft7Validator(schema, registry=registry)


@dataclass(frozen=True, slots=True)
class Rollback:
    service: str = Arg(description="Service name as shown in deployctl ls")
    to: str | None = Flag(default=None, description="Release tag to roll back to", short="t")
    strategy: Literal["fast", "safe"] = Flag(default="safe", description="Rollout strategy")
    replicas: int = Flag(default=1, description="Replica count to keep warm")
    tags: tuple[str, ...] = Flag(default=(), description="Labels to attach")
    dry_run: bool = Flag(default=False, description="Plan the rollback, write nothing")


@dataclass(frozen=True, slots=True)
class Plan:
    effect: str
    service: str
    release: str
    strategy: str
    replicas: int
    tags: tuple[str, ...]
    dry_run: bool
    would_affect: Affects | None = None


@dataclass(frozen=True, slots=True)
class Status:
    service: str = Arg(description="Service name")


@pytest.fixture
def app() -> App:
    app = App("deployctl", version="1.4.0", description="Deploy things")
    app.exit_code(
        "DEPLOY_CONFLICT",
        79,
        description="Target already has a deployment in progress",
        retryable=False,
        side_effects="none",
    )
    app.exit_code(
        "UPSTREAM_TIMEOUT",
        80,
        description="Registry did not respond within the deadline",
        retryable=True,
        side_effects="none",
    )
    deploy = app.group("deploy", description="Manage deployments")

    @deploy.command(
        "rollback",
        description="Roll a service back to its previous release",
        danger_level="destructive",
        required_scopes=["deploy:write"],
        exit_codes=["DEPLOY_CONFLICT", "UPSTREAM_TIMEOUT"],
        examples=[("Plan a rollback", "deployctl deploy rollback api --to 1.3.9 --dry-run")],
        has_network_io=True,
    )
    def rollback(args: Rollback, ctx: Ctx) -> Plan:
        if args.service == "locked":
            raise Exit.DEPLOY_CONFLICT("deployment in progress", context={"active": "1.4.0"})
        if args.service == "slow":
            raise Exit.UPSTREAM_TIMEOUT("registry timed out", retry_after_ms=500)
        if args.service == "buggy":
            raise Exit.NOT_DECLARED("handler bug")
        return Plan(
            "would_update" if args.dry_run else "updated",
            args.service,
            args.to or "previous",
            args.strategy,
            args.replicas,
            args.tags,
            args.dry_run,
            Affects(f"Rolls {args.service} back", (f"service/{args.service}",), 1)
            if args.dry_run
            else None,
        )

    @deploy.command(
        "status",
        description="Show the active release of a service",
        danger_level="safe",
        exit_codes=(),
    )
    def status(args: Status, ctx: Ctx) -> list[dict[str, str]]:
        return [{"service": args.service, "release": "1.4.0"}]

    return app
