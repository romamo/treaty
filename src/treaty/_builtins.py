"""Built-ins every app gets that yield to an app command of the same name (13-D1):
``doctor`` (REQ-O-026, REQ-O-031, REQ-C-018), ``cleanup`` (REQ-C-011, REQ-O-027),
``status`` (REQ-O-028), ``audit-log`` (REQ-O-030), and ``completion``."""

from __future__ import annotations

import datetime as dt
import errno
import glob
import json
import os
import shlex
import shutil
import stat
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from ._atomic import write_atomic
from ._auth import Expired
from ._cache import cache_dir
from ._changelog import ChangelogEntry, version_key
from ._command_table import (
    AUDIT_LOG_PATH,
    CHANGELOG_PATH,
    CLEANUP_PATH,
    COMPLETION_PATH,
    DOCTOR_PATH,
    GENERATE_SKILLS_PATH,
    MCP_VALIDATE_PATH,
    STATUS_PATH,
)
from ._completion import Shell, script, tree
from ._config import local_config, user_config
from ._context import Ctx
from ._declare import SideEffect, SideEffectType
from ._deps import (
    Check,
    CheckFn,
    Endpoint,
    Found,
    Version,
    dependency_result,
    find,
    on_path,
    tool_check,
)
from ._effect import Affects
from ._env import AUDIT_LOG, app_var
from ._errors import CliExit, ParseError
from ._flags import Arg, Flag
from ._idempotency import state_dir
from ._journal import (
    command_matches,
    command_words,
    entry_time,
    parse_since,
    read_entries,
    resolve,
)
from ._mcp_shared import NO_BINDINGS, Bindings
from ._meta import find_project_root
from ._mode import Format
from ._out import Out
from ._redact import scrub
from ._schema import MAX_OUTPUT_DEPTH
from ._session import outputs
from ._skills import render, skill_file
from ._tools import ToolEntry, tool_entries, tool_fields
from ._values import CommandPath, ExitCodeName

if TYPE_CHECKING:
    from ._app import App

DOCTOR_CHECKS_FAILED = "DOCTOR_CHECKS_FAILED"
_ANY_VERSION = r"(\d+(?:\.\d+)+)"


@dataclass(frozen=True, slots=True)
class DoctorArgs:
    """``doctor`` takes nothing"""


def register_doctor(app: App) -> None:
    @app.command(
        DOCTOR_PATH.value,
        description="Check the tool's dependencies, the programs its commands run, its state "
        "and config directories, and the app's own checks; exit 4 with "
        "DOCTOR_CHECKS_FAILED lists a fix for each failure",
        danger_level="safe",
        exit_codes=(),
        ordered=True,  # dependencies and checks are sorted by name here
        has_network_io=any(isinstance(c, Endpoint) for c in app.checks),
        examples=[("Check the environment before first use", f"{app.name} doctor")],
    )
    def doctor(args: DoctorArgs, ctx: Ctx) -> dict[str, object]:
        declared = {d.name: d for d in app.dependencies}
        found = {name: find(d.check_command, d.version_regex, ctx) for name, d in declared.items()}
        dependencies = [dependency_result(declared[n], found[n], ctx) for n in sorted(declared)]
        # Every dependency is a check too (REQ-O-026), at the highest minimum anything needs
        # None is any version: the program is only looked up on PATH, never run
        needed: dict[str, tuple[Version | None, list[str]]] = {
            name: (d.minimum, []) for name, d in declared.items()
        }
        for path, command in app.commands.items():
            for tool, minimum in command.required_tools.items():
                current, users = needed.get(tool, (minimum, []))
                floors = [v for v in (current, minimum) if v is not None]
                highest = max(floors, key=lambda v: v.key) if floors else None
                needed[tool] = (highest, [*users, path.value])
        checks = _framework_checks(app, ctx)
        for tool in sorted(needed):
            minimum, users = needed[tool]
            dep = declared.get(tool)
            seen: Found
            if dep is not None:
                seen = found[tool]
            elif minimum is None:
                seen = on_path(tool, ctx)
            else:
                seen = find((tool, "--version"), _ANY_VERSION, ctx)
            fix = None if dep is None else dep.fix_command
            checks.append(tool_check(tool, minimum, seen, fix, users))
        checks += [_app_check(check, ctx) for check in app.checks]
        checks.sort(key=lambda c: str(c["name"]))
        report: dict[str, object] = {"checks": checks, "dependencies": dependencies}
        failed = [e for e in checks if not e["ok"]]
        if failed:
            raise CliExit(
                ExitCodeName("PRECONDITION"),
                f"{len(failed)} of {len(checks)} checks failed",
                code=DOCTOR_CHECKS_FAILED,
                context={"failed": sorted(str(e["name"]) for e in failed)},
                fix_required="Apply the fix listed for each failed check in data.checks",
                data=report,
            )
        return report


def _app_check(check: CheckFn, ctx: Ctx) -> dict[str, object]:
    """One ``App(checks=)`` result; a failure without a fix would leave an agent stuck"""
    result = check(ctx)
    name = getattr(check, "__qualname__", type(check).__name__)
    if not isinstance(result, Check):
        raise CliExit(
            ExitCodeName("GENERAL_ERROR"),
            f"the doctor check {name} returned {type(result).__name__}, not a treaty.Check",
            code="INVALID_OUTPUT",
            context={"check": name},
        )
    if not result.ok and result.fix is None:
        raise CliExit(
            ExitCodeName("GENERAL_ERROR"),
            f"the doctor check {result.name!r} failed without a fix",
            code="INVALID_OUTPUT",
            context={"check": result.name},
            fix_required="give the failing treaty.Check a fix=, the shell command that resolves it",
        )
    return result.to_json()


def _framework_checks(app: App, ctx: Ctx) -> list[dict[str, object]]:
    """The state directory and the user config directory can be written (REQ-O-026)"""
    config = user_config(app.name, ctx.env)
    wanted = (
        ("state-dir", state_dir(app.name, app.state_dir, ctx.env)),
        ("config-dir", None if config is None else config.parent),
    )
    return [_writable(name, where).to_json() for name, where in wanted if where is not None]


def _writable(name: str, where: Path) -> Check:
    """``where`` can be made and written: its nearest existing ancestor is a writable
    directory"""
    found = where.absolute()
    while not found.exists() and found != found.parent:
        found = found.parent
    quoted = shlex.quote(str(found))
    if not found.is_dir():
        return Check(name, False, f"mv {quoted} {quoted}.bak", error=f"{found} is not a directory")
    if not os.access(found, os.W_OK):
        return Check(name, False, f"chmod u+w {quoted}", error=f"{found} is not writable")
    return Check(name, True)


SCOPES: dict[str, frozenset[SideEffectType]] = {
    "all": frozenset({SideEffectType.TEMP, SideEffectType.CACHE, SideEffectType.LOG}),
    "temp": frozenset({SideEffectType.TEMP}),
    "cache": frozenset({SideEffectType.CACHE}),
    "logs": frozenset({SideEffectType.LOG}),
}
"""What ``cleanup --scope`` removes; ``credential``, ``config``, and ``output`` paths never
(REQ-O-027)"""
KEPT = frozenset({SideEffectType.CREDENTIAL, SideEffectType.CONFIG, SideEffectType.OUTPUT})
"""Paths ``cleanup`` never removes, even when a wider glob or a directory covers them"""


@dataclass(frozen=True, slots=True)
class CleanupArgs:
    dry_run: bool = Flag(default=False, description="List what would be removed; remove nothing")
    scope: Literal["all", "temp", "cache", "logs"] = Flag(
        default="all", description="Which declared side effects to remove; all is the other three"
    )
    min_age: int = Flag(
        default=0,
        description="Keep every path changed within this many seconds; they are listed "
        "under skipped",
    )

    def __post_init__(self) -> None:
        if self.min_age < 0:
            raise ParseError(
                "--min-age is a whole number of seconds, 0 or more",
                context={"flag": "min-age", "value": self.min_age},
            )


@dataclass(frozen=True, slots=True)
class Freed:
    path: str
    type: str
    bytes_freed: int


@dataclass(frozen=True, slots=True)
class Cleaned:
    effect: str
    total_bytes_freed: int
    skipped: list[str]
    """Paths in scope changed within ``--min-age`` seconds, left in place"""
    failed: list[str]
    """Paths it could not remove, such as one holding a read-only directory"""
    cleaned: list[Freed] = Out(sort_key="path")
    """Every path removed, with the bytes it held; empty in a dry run"""
    would_affect: Affects | None = None


def register_cleanup(app: App) -> None:
    @app.command(
        CLEANUP_PATH.value,
        description="Remove the temp, cache, and log paths the tool's commands declare in "
        "filesystem_side_effects, its caches, and the output files commands handed out",
        danger_level="destructive",
        exit_codes=(),
        mcp=False,  # a terminal's chore, not an agent's tool (#281)
        examples=[
            ("See what would be removed", f"{app.name} cleanup --dry-run"),
            (
                "Remove temp files older than an hour",
                f"{app.name} cleanup --scope temp --min-age 3600 --confirm-destructive",
            ),
        ],
    )
    def cleanup(args: CleanupArgs, ctx: Ctx) -> Cleaned:
        kinds = SCOPES[args.scope]
        found = {p: kind for p, kind in inventory(app, ctx) if kind in kinds}
        now = time.time()
        measured = {p: _measure(Path(p)) for p in sorted(found)}
        # A path gone since the inventory, removed by its own run meanwhile, is not listed
        sizes = {p: size for p, size in measured.items() if size is not None}
        skipped = [p for p, (_, newest) in sizes.items() if now - newest < args.min_age]
        paths = [p for p in sizes if p not in skipped]
        if args.dry_run:
            what = {"all": "", "temp": "temp ", "cache": "cache ", "logs": "log "}[args.scope]
            summary = f"Removes {len(paths)} {what}paths"
            affects = Affects(summary, tuple(paths), len(paths))
            return Cleaned("would_delete", 0, skipped, [], [], affects)
        failed = [p for p in paths if not _removed(Path(p))]
        if failed:
            ctx.warn(
                "CLEANUP_INCOMPLETE",
                f"{len(failed)} paths could not be removed; see data.failed",
                paths=failed,
            )
        freed = [Freed(p, found[p].value, sizes[p][0]) for p in paths if p not in failed]
        total = sum(f.bytes_freed for f in freed)
        return Cleaned("deleted" if freed else "noop", total, skipped, failed, freed)


def _removed(target: Path) -> bool:
    """Remove a path, a symlink as the link itself; False when some of it stays"""
    try:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()
    except OSError:
        return False
    return True


def inventory(app: App, ctx: Ctx) -> list[tuple[str, SideEffectType]]:
    """Every existing path the tool's side effects cover: the declared ones, the output
    files commands handed out, and the caches (REQ-C-011, REQ-F-043, REQ-O-018)"""
    found: dict[str, SideEffectType] = {}
    kept: list[Path] = []
    products: list[Path] = []
    every = list(declared(app, ctx.env.get("HOME"), ctx.cwd))
    _warn_unresolved(ctx, unresolved(app, every), "left in place; run cleanup inside it")
    for item in every:
        if item.effect.kind in KEPT:
            # Both where it is and, through a symlink, what it is: two spellings of one
            # directory, such as /tmp and /private/tmp on macOS, must not slip past. A
            # match never removed through its symlink still holds what it reaches (#227)
            reached = [*item.matches, *item.excluded]
            spots = [s for m in reached for s in (_located(m), Path(m).resolve())]
            kept.extend(spots)
            if item.effect.kind is SideEffectType.OUTPUT:
                products.extend(spots)
        else:
            found.update(dict.fromkeys(item.matches, item.effect.kind))
    if ctx._session is not None:
        # REQ-F-043: ctx.output_file files; running sessions remove their own
        found.update(
            dict.fromkeys((str(p) for p in outputs(ctx._session.root)), SideEffectType.TEMP)
        )
    for command_path, command in app.commands.items():
        where = None if command.cache is None else cache_dir(app.name, command_path.value, ctx.env)
        if where is not None and where.exists():
            found[str(where)] = SideEffectType.CACHE  # wherever XDG_CACHE_HOME put it
    # REQ-O-027: a path another glob also declares, or a directory holding one, stays;
    # so does anything inside an output path, which is part of the command's product.
    # Compared by name and by file identity: a case-insensitive filesystem spells one
    # directory several ways
    holding = {i for k in kept for i in _lineage(k)}
    product_ids = {i for k in products if (i := _identity(k, follow=True)) is not None}
    held = sorted(
        p
        for p in found
        if any(k.is_relative_to(_located(p)) for k in kept)
        or any(_located(p).is_relative_to(k) for k in products)
        or _identity(_located(p), follow=False) in holding
        or not product_ids.isdisjoint(_lineage(_located(p)))
    )
    if held:
        ctx.warn(
            "CLEANUP_KEPT",
            f"{len(held)} paths are or hold a credential, config, or output path; left in place",
            paths=held,
        )
    return sorted((p, kind) for p, kind in found.items() if p not in held)


UNREACHABLE = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.ELOOP})
"""Why a path cannot be looked at: gone, under a file, under a directory it may not
search, or behind a symlink loop, as a kept symlink's target may be"""
LINK_LOOP = 1921
"""Windows' ERROR_CANT_RESOLVE_FILENAME, its symlink loop, which carries no ELOOP"""


def _identity(path: Path, *, follow: bool) -> tuple[int, int] | None:
    """The device and inode of ``path``, a symlink itself unless ``follow``; None when it
    cannot be reached (see ``UNREACHABLE``) or the filesystem reports no inode, which
    identifies nothing"""
    try:
        st = path.stat() if follow else path.lstat()
    except OSError as exc:
        if exc.errno not in UNREACHABLE and getattr(exc, "winerror", None) != LINK_LOOP:
            raise
        return None
    return None if st.st_ino == 0 else (st.st_dev, st.st_ino)


def _lineage(path: Path) -> set[tuple[int, int]]:
    """The identities of ``path``, a symlink itself, and of each directory above it"""
    own = _identity(path, follow=False)
    above = (_identity(d, follow=True) for d in path.parents)
    return {i for i in (own, *above) if i is not None}


def _located(path: str) -> Path:
    """Where ``path`` is, its directory resolved and the last segment kept: what cleanup
    removes, a symlink as the link itself"""
    where = Path(path)
    return where.parent.resolve() / where.name


@dataclass(frozen=True, slots=True)
class Declared:
    """A declared side effect as this run resolves it"""

    command: CommandPath
    effect: SideEffect
    pattern: str | None
    """The absolute glob; None for a ``{project_root}/`` path whose project was not found"""
    matches: list[str]
    """The paths it covers now, in native form"""
    excluded: list[str]
    """The paths its glob matches that it does not cover, reached through a symlink a
    wildcard matched or resolving outside the project: never removed through, but a kept
    kind still holds what they reach"""


@dataclass(frozen=True, slots=True)
class Unresolved:
    """A ``{project_root}/`` declaration whose project no marker locates from the cwd"""

    command: CommandPath
    path: str
    markers: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {"command": self.command.value, "path": self.path, "markers": list(self.markers)}


def declared(app: App, home: str | None, cwd: Path) -> Iterator[Declared]:
    """Each declared side effect with its absolute glob and the paths it matches now, in
    native form (declarations use ``/``, which Windows would leave mixed with ``\\``);
    a ``~/`` one is left out without a home. A ``{project_root}/`` one resolves against
    the command's ``project_root=`` markers from ``cwd`` up, never the cwd itself: with no
    marker found it has no pattern and no matches, nor with one found at ``/``, the home
    directory, or above it (see ``_cleanable``), and a match whose directory resolves
    outside the project, through a symlink, is left out: ``excluded`` holds it"""
    roots: dict[tuple[str, ...], Path | None] = {}
    for path, command in sorted(app.commands.items(), key=lambda kv: kv[0].value):
        for effect in command.filesystem_side_effects:
            project: Path | None = None
            if effect.in_project:
                markers = command.project_root
                if markers not in roots:
                    roots[markers] = _cleanable(find_project_root(cwd, markers), home)
                project = roots[markers]
                if project is None:
                    yield Declared(path, effect, None, [], [])
                    continue
            pattern = effect.pattern(home, project)
            if pattern is None:
                continue
            where = glob.escape(pattern).replace("[*]", "*")
            found = glob.glob(where, include_hidden=True)
            every = [os.path.normpath(m) for m in found]
            matches = [m for m in every if not _linked(m, pattern)]
            if project is not None:
                inside = project.resolve()
                matches = [m for m in matches if Path(m).parent.resolve().is_relative_to(inside)]
            excluded = sorted(set(every) - set(matches))
            yield Declared(path, effect, pattern, sorted(matches), excluded)


def _cleanable(root: Path | None, home: str | None) -> Path | None:
    """``root`` unless it is ``/``, the home directory, or a directory above it: a stray
    marker there, such as a dotfiles repository's ``.git`` in ``~``, is no project, and
    cleanup would remove the user's own ``~/tmp/...`` from any directory under it"""
    if root is None:
        return None
    real = root.resolve()
    if real == Path(real.anchor) or (home and Path(home).resolve().is_relative_to(real)):
        return None
    return root


def unresolved(app: App, found: Sequence[Declared]) -> list[Unresolved]:
    """The ``{project_root}/`` declarations no project was found for"""
    return [
        Unresolved(d.command, d.effect.path, app.commands[d.command].project_root)
        for d in found
        if d.pattern is None
    ]


def _warn_unresolved(ctx: Ctx, missing: Sequence[Unresolved], what: str) -> None:
    if missing:
        ctx.warn(
            "PROJECT_ROOT_NOT_FOUND",
            f"{len(missing)} declared paths are under a project no marker locates from "
            f"{ctx.cwd} up (one at /, the home directory, or above it is not taken); {what}",
            paths=[m.to_json() for m in missing],
            cwd=str(ctx.cwd),
        )


def _linked(match: str, pattern: str) -> bool:
    """Whether ``match`` was reached through a symlink a wildcard matched, or one below
    it: cleaning it would remove what the link points at. The declared prefix may hold
    links, such as ``/tmp`` on macOS; the match itself is removed as a link."""
    parts = Path(match).parts
    first = next((i for i, p in enumerate(Path(pattern).parts) if "*" in p), len(parts))
    return any(Path(*parts[: i + 1]).is_symlink() for i in range(first, len(parts) - 1))


def _bytes(path: Path) -> int:
    """The bytes under ``path``; 0 once it is gone"""
    measured = _measure(path)
    return 0 if measured is None else measured[0]


def _measure(path: Path) -> tuple[int, float] | None:
    """The bytes of the files under ``path`` and its newest modification time, symlinks
    not followed; None when ``path`` is gone"""
    try:
        top = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(top.st_mode):
        return top.st_size, top.st_mtime
    size, newest = 0, top.st_mtime
    for root, dirs, files in os.walk(path):
        for name in (*dirs, *files):
            try:
                st = Path(root, name).lstat()
            except FileNotFoundError:  # removed by someone else since the walk listed it
                continue
            newest = max(newest, st.st_mtime)
            size += 0 if stat.S_ISDIR(st.st_mode) else st.st_size
    return size, newest


@dataclass(frozen=True, slots=True)
class StatusArgs:
    show_side_effects: bool = Flag(
        default=False,
        description="List every declared filesystem side effect with the paths it covers "
        "and their sizes",
    )
    show_state_files: bool = Flag(
        default=False,
        description="List the tool's state files: config, idempotency records, the audit "
        "log, and declared credential and config paths; values are never shown",
    )


def register_status(app: App) -> None:
    @app.command(
        STATUS_PATH.value,
        description="Show the tool's local state: side-effect paths with sizes, state files, "
        "and whether a credential is active; --show-config shows the settings",
        danger_level="safe",
        exit_codes=(),
        ordered=True,  # sorted by command, then declaration order
        examples=[
            ("Everything", f"{app.name} status"),
            ("What cleanup would remove", f"{app.name} status --show-side-effects"),
            ("The effective settings and their sources", f"{app.name} status --show-config"),
        ],
    )
    def status(args: StatusArgs, ctx: Ctx) -> dict[str, object]:
        both = not args.show_side_effects and not args.show_state_files
        report: dict[str, object] = {}
        if both or args.show_side_effects:
            report["side_effects"] = _side_effects(app, ctx)
        if both or args.show_state_files:
            report["state_files"] = _state_files(app, ctx)
            if app.credentials is not None:
                scopes = app.credentials.active_scopes(ctx)
                report["logged_in"] = scopes is not None and not isinstance(scopes, Expired)
                if isinstance(scopes, Expired):
                    report["token_expires"] = scopes.iso
        return report


def _side_effects(app: App, ctx: Ctx) -> list[dict[str, object]]:
    """``status --show-side-effects`` (REQ-C-011, REQ-O-028)"""
    entries: list[dict[str, object]] = []
    every = list(declared(app, ctx.env.get("HOME"), ctx.cwd))
    _warn_unresolved(ctx, unresolved(app, every), "they are listed with no paths")
    for item in every:
        paths = [{"path": str(Path(m).resolve()), "bytes": _bytes(Path(m))} for m in item.matches]
        entry: dict[str, object] = {"command": item.command.value, "type": item.effect.type}
        if item.pattern is not None:
            # An unresolved project path has no absolute pattern to show (REQ-O-028)
            entry["pattern"] = str(Path(item.pattern).resolve())
        entry["paths"] = paths
        entry["bytes"] = sum(int(p["bytes"]) for p in paths)  # type: ignore[call-overload]
        if item.effect.clearable_with is not None:
            entry["clearable_with"] = item.effect.clearable_with
        entries.append(entry)
    return entries


def _state_files(app: App, ctx: Ctx) -> list[dict[str, object]]:
    """``status --show-state-files``: where the tool keeps state, never what it holds"""
    wanted: list[tuple[str, Path | None]] = [
        # Where App(config_root_flag=, config_root_env=) put it, else the cwd (#303)
        ("project config", ctx._project_config or local_config(app.name, ctx.cwd)),
        ("user config", user_config(app.name, ctx.env)),
        ("idempotency records", state_dir(app.name, app.state_dir, ctx.env)),
    ]
    # Only while the log is on, as in meta.audit_log_path (REQ-O-030)
    wanted.append(("audit log", resolve(app.audit_log, app.name, ctx.env).path))
    for item in declared(app, ctx.env.get("HOME"), ctx.cwd):
        if item.effect.kind in (SideEffectType.CREDENTIAL, SideEffectType.CONFIG):
            purpose = f"{item.effect.type} of {item.command.value}"
            wanted += [(purpose, Path(m)) for m in item.matches]
    files: list[dict[str, object]] = []
    for purpose, where in wanted:
        if where is None:
            continue
        exists = where.exists()
        files.append(
            {
                "path": str(where.resolve()),
                "purpose": purpose,
                "exists": exists,
                "bytes": _bytes(where) if exists else 0,
            }
        )
    return files


@dataclass(frozen=True, slots=True)
class ChangelogArgs:
    since: str | None = Flag(
        default=None,
        pattern_type="semver",
        description="Only versions after this one, such as the version a caller was built against",
    )


@dataclass(frozen=True, slots=True)
class Changelog:
    entries: list[ChangelogEntry] = Out(ordered=True)
    """Newest first"""


def register_changelog(app: App) -> None:
    @app.command(
        CHANGELOG_PATH.value,
        description="The history of schema changes, newest first: each version's added, "
        "removed, and changed field paths and whether it breaks callers",
        danger_level="safe",
        exit_codes=(),
        examples=[
            ("Every version", f"{app.name} changelog"),
            ("What changed since 1.0.0", f"{app.name} changelog --since 1.0.0"),
        ],
    )
    def changelog(args: ChangelogArgs, ctx: Ctx) -> Changelog:
        if args.since is None:
            return Changelog(list(app.changelog))
        since = version_key(args.since)
        return Changelog([e for e in app.changelog if version_key(e.version) > since])


@dataclass(frozen=True, slots=True)
class GenerateSkillsArgs:
    output_dir: Path = Flag(
        default=Path("skills"), description="Directory to write the skill files to"
    )


@dataclass(frozen=True, slots=True)
class SkillFile:
    path: str
    type: str
    """``context`` for CONTEXT.md, ``skill`` for a command's file"""
    command: str | None
    format: str = "markdown"


@dataclass(frozen=True, slots=True)
class Skills:
    effect: str
    skills: list[SkillFile] = Out(sort_key="path")


def register_generate_skills(app: App) -> None:
    @app.command(
        GENERATE_SKILLS_PATH.value,
        description="Write agent skill files from the command schemas: CONTEXT.md and one "
        "SKILL-<command>.md per command, each with YAML frontmatter",
        danger_level="mutating",
        exit_codes=(),
        mcp=False,  # a terminal's chore, not an agent's tool (#281)
        examples=[
            ("Write ./skills", f"{app.name} generate-skills"),
            (
                "Write them beside the project's agent docs",
                f"{app.name} generate-skills --output-dir docs/agent-skills",
            ),
        ],
    )
    def generate_skills(args: GenerateSkillsArgs, ctx: Ctx) -> Skills:
        where = (ctx.cwd / args.output_dir).resolve()
        files: list[SkillFile] = []
        changed = existed = 0
        paths = {skill_file(p): p for p in app.commands}
        rendered = render(app)
        try:
            where.mkdir(parents=True, exist_ok=True)
            for name, text in rendered.items():
                target = where / name
                old = target.read_text(encoding="utf-8") if target.is_file() else None
                existed += old is not None
                if old != text:
                    write_atomic(target, text, new_mode=0o644)
                    changed += 1
        except OSError as exc:
            raise CliExit(
                ExitCodeName("PRECONDITION"),
                f"cannot write the skill files to {where}: {exc.strerror or exc}",
                code="OUTPUT_DIR_UNWRITABLE",
                context={"output_dir": str(where)},
                fix_required="pass --output-dir a directory you can write",
            ) from None
        for name in rendered:
            target = where / name
            path = paths.get(name)
            kind = "context" if path is None else "skill"
            files.append(SkillFile(str(target), kind, None if path is None else path.value))
        effect = "noop" if not changed else "updated" if existed else "created"
        return Skills(effect, files)


SCHEMA_DRIFT_DETECTED = "SCHEMA_DRIFT_DETECTED"


@dataclass(frozen=True, slots=True)
class McpValidateArgs:
    mcp_schema_file: Path = Flag(
        description="The MCP tool list to compare, as treaty-mcp module:app --list-tools writes it"
    )


@dataclass(frozen=True, slots=True)
class McpValidateServeArgs(McpValidateArgs):
    """``mcp-validate`` of an app whose ``mcp serve`` provides tools (#240) or selects
    commands (#281)"""

    serve_args: str = Flag(
        default="{}",
        description="mcp serve's startup arguments as one JSON object, field names with "
        "underscores as in an exec line; the commands they select and the tools they "
        "provide are compared",
    )

    def __post_init__(self) -> None:
        try:
            loaded = json.loads(self.serve_args)
        except ValueError as exc:
            raise ParseError(
                f"--serve-args is not JSON: {exc}",
                context={"flag": "serve-args"},
                suggestion='pass an object such as {"project": "."}',
            ) from None
        if not isinstance(loaded, dict):
            raise ParseError(
                "--serve-args is a JSON object of mcp serve's startup arguments",
                context={"flag": "serve-args"},
                suggestion='pass an object such as {"project": "."}',
            )


@dataclass(frozen=True, slots=True)
class FieldDrift:
    command: str
    field: str | None
    """``input.<flag>`` or ``data.<field>``; None for a whole tool the CLI no longer has"""


@dataclass(frozen=True, slots=True)
class TypeDrift:
    command: str
    field: str
    cli_type: str
    mcp_type: str


@dataclass(frozen=True, slots=True)
class Drift:
    added: list[FieldDrift]
    """In the CLI schema, not the MCP one"""
    removed: list[FieldDrift]
    """In the MCP schema, not the CLI one"""
    changed: list[TypeDrift]
    missing_from_mcp: list[str]
    """CLI commands the MCP schema has no tool for"""


@dataclass(frozen=True, slots=True)
class McpValidation:
    drift: Drift


def register_mcp_validate(app: App) -> None:
    """``mcp-validate``; with ``--serve-args`` when ``McpServe(tools=)`` provides tools,
    ``McpServe(commands=)`` selects commands, or ``McpServe(bind=)`` fixes fields, which
    only the server's startup arguments decide (#240, #281, #285)"""
    spec = app.mcp
    providing = spec is not None and (
        spec.tools is not None or spec.commands is not None or spec.bind is not None
    )
    declare = app.command(
        MCP_VALIDATE_PATH.value,
        description="Compare a saved MCP tool list with the current command schemas; drift "
        "exits 1 with SCHEMA_DRIFT_DETECTED and the diff in data",
        danger_level="safe",
        exit_codes=("NOT_FOUND",),
        examples=[
            (
                "Check the committed tool list in CI",
                f"{app.name} mcp-validate --mcp-schema-file mcp.json",
            )
        ],
    )
    if providing:
        settings = app._settings_cls

        def with_provided(args: McpValidateServeArgs, ctx: Ctx, *given: object) -> McpValidation:
            held = {} if settings is None else {settings: given[0]}
            return _validate(app, args, ctx, *_served_tools(app, args.serve_args, ctx, held))

        # The settings, which McpServe(tools=) may take (#302), are handed in by type
        from ._mcp_serve import sign_handler

        sign_handler(
            with_provided,
            McpValidateServeArgs,
            () if settings is None else (settings,),
            McpValidation,
        )
        declare(with_provided)
    else:

        def mcp_validate(args: McpValidateArgs, ctx: Ctx) -> McpValidation:
            return _validate(app, args, ctx, [], None, NO_BINDINGS)

        declare(mcp_validate)


def _served_tools(
    app: App, raw: str, ctx: Ctx, held: Mapping[type, object]
) -> tuple[list[ToolEntry], frozenset[CommandPath] | None, Bindings]:
    """The tools ``mcp serve`` provides, the commands it selects, and the fields it binds
    given ``raw``, its startup arguments as JSON: read as an exec line's, and handed to
    ``McpServe(tools=)``, ``McpServe(commands=)``, and ``McpServe(bind=)``; ``setup``
    does not run. ``held`` is what the run has, such as the settings; the resources
    ``tools`` takes are acquired as ``mcp serve`` would, and released when this run ends"""
    from ._mcp_serve import (
        MCP_SERVE_PATH,
        bound_values,
        provided_tools,
        provider_resources,
        served_commands,
    )
    from ._parse import build_from_mapping
    from ._resources import Resolver

    assert app.mcp is not None
    command = app.commands[MCP_SERVE_PATH]
    try:
        invocation = build_from_mapping(command, json.loads(raw), ctx.env)
    except ParseError as exc:
        raise ParseError(
            f"--serve-args: {exc.message}",
            context={"flag": "serve-args", **exc.context},
            suggestion=exc.suggestion,
        ) from None
    served = served_commands(app, app.mcp, invocation.args)
    bindings = bound_values(app, app.mcp, invocation.args, served)
    resolver = Resolver(command.resource_graph, invocation.args, ctx, held)
    resources = resolver.all(provider_resources(app, app.mcp))
    provided = provided_tools(app, app.mcp, invocation.args, ctx, resources, served=served)
    return [p.entry() for p in provided.values()], served, bindings


def _validate(
    app: App,
    args: McpValidateArgs,
    ctx: Ctx,
    provided: Sequence[ToolEntry],
    served: frozenset[CommandPath] | None,
    bindings: Bindings,
) -> McpValidation:
    listed = _read_tools(ctx.cwd / args.mcp_schema_file)
    live = {e.name: e for e in (*tool_entries(app, served, bindings), *provided)}
    drift = Drift([], [], [], [])
    # A provided tool is no command: its drift is named by the tool
    named = {e.name for e in provided}
    for name, entry in live.items():
        where = name if name in named else entry.path.value
        tool = listed.get(name)
        if tool is None:
            drift.missing_from_mcp.append(where)
            continue
        cli = tool_fields({"inputSchema": entry.input_schema, "outputSchema": entry.output_schema})
        mcp = tool_fields(tool)
        drift.added.extend(FieldDrift(where, f) for f in sorted(set(cli) - set(mcp)))
        drift.removed.extend(FieldDrift(where, f) for f in sorted(set(mcp) - set(cli)))
        drift.changed.extend(
            TypeDrift(where, f, cli[f], mcp[f])
            for f in sorted(set(cli) & set(mcp))
            if cli[f] != mcp[f]
        )
    drift.removed.extend(FieldDrift(name, None) for name in sorted(set(listed) - set(live)))
    result = McpValidation(drift)
    if drift.added or drift.removed or drift.changed or drift.missing_from_mcp:
        raise CliExit(
            ExitCodeName("GENERAL_ERROR"),
            "the MCP tool list differs from the CLI's command schemas",
            code=SCHEMA_DRIFT_DETECTED,
            context={"mcp_schema_file": str(args.mcp_schema_file)},
            fix_required=f"regenerate it: {_lister(app)} > {args.mcp_schema_file}",
            data=result,
        )
    return result


def _lister(app: App) -> str:
    """What writes the tool list: the app's own ``mcp serve``, which lists provided tools
    too, else ``treaty-mcp``"""
    if app.mcp is not None:
        return f"{app.name} mcp serve --list-tools"
    return "treaty-mcp <module>:app --list-tools"


def _read_tools(path: Path) -> dict[str, dict[str, object]]:
    """The tools of an MCP ``tools/list`` result or ``treaty-mcp --list-tools`` file"""
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CliExit(
            ExitCodeName("NOT_FOUND"),
            f"no MCP schema file at {path}",
            context={"mcp_schema_file": str(path)},
        ) from None
    except (OSError, ValueError) as exc:
        raise CliExit(
            ExitCodeName("PRECONDITION"),
            f"{path} cannot be read as JSON: {exc}",
            code="MCP_SCHEMA_INVALID",
            context={"mcp_schema_file": str(path)},
        ) from None
    tools = loaded.get("tools") if isinstance(loaded, dict) else None
    if not isinstance(tools, list) or not all(
        isinstance(t, dict) and isinstance(t.get("name"), str) for t in tools
    ):
        raise CliExit(
            ExitCodeName("PRECONDITION"),
            f"{path} has no tools list of named tools",
            code="MCP_SCHEMA_INVALID",
            context={"mcp_schema_file": str(path)},
            fix_required="write it with treaty-mcp <module>:app --list-tools",
        )
    return {t["name"]: t for t in tools}


AUDIT_LOG_DISABLED = "AUDIT_LOG_DISABLED"
AUDIT_LINES_UNREADABLE = "AUDIT_LINES_UNREADABLE"


@dataclass(frozen=True, slots=True)
class AuditLogArgs:
    since: str | None = Flag(
        default=None,
        description="Only entries from this long ago, such as 30s, 15m, 1h, or 7d, or since "
        "this ISO 8601 time with a UTC offset",
    )
    command: str | None = Flag(
        default=None,
        description="Only entries of this command path or the commands under it: config "
        "matches config set but not configure",
    )
    trace_id: str | None = Flag(default=None, description="Only entries with this trace ID")
    limit: int | None = Flag(
        default=None, description="Most entries to return, the newest; default every entry"
    )

    def __post_init__(self) -> None:
        if self.since is not None:
            parse_since(self.since, dt.datetime.now(dt.UTC))  # a bad value exits 2
        if self.limit is not None and self.limit < 1:
            raise ParseError(
                "--limit is a whole number of at least 1",
                context={"flag": "limit", "value": self.limit},
            )


def register_audit_log(app: App) -> None:
    """On every app, since the operator can turn the log on for any of them (REQ-O-030)"""

    @app.command(
        AUDIT_LOG_PATH.value,
        description="Query the opt-in audit log: one entry per invocation, oldest first, with "
        "its arguments (secrets redacted), exit code, duration, warning codes, and request, "
        "trace, and session ids; exit 4 with AUDIT_LOG_DISABLED while the log is off",
        danger_level="safe",
        exit_codes=(),
        streaming=True,
        mcp=False,  # the operator's record of what agents ran, not theirs to read (#281)
        examples=[
            ("Invocations of the past hour", f"{app.name} audit-log --since 1h --format jsonl"),
            ("One trace", f"{app.name} audit-log --trace-id abc123"),
        ],
    )
    def audit_log(args: AuditLogArgs, ctx: Ctx) -> Iterator[dict[str, object]]:
        setting = resolve(app.audit_log, app.name, ctx.env)
        path = setting.path
        variable = app_var(app.name, AUDIT_LOG.key)
        if path is None:
            fix = (
                f"Set {variable} to an absolute path, or set XDG_STATE_HOME or HOME"
                if setting.enabled
                else f"Set {variable}=1 for future invocations; invocations made while the "
                "log was disabled were not recorded"
            )
            raise CliExit(
                ExitCodeName("PRECONDITION"),
                "The audit log is not enabled for this tool"
                if not setting.enabled
                else "The audit log has no home directory to live in",
                code=AUDIT_LOG_DISABLED,
                context={"variable": variable},
                fix_required=fix,
            )
        since = None if args.since is None else parse_since(args.since, dt.datetime.now(dt.UTC))
        wanted = None if args.command is None else command_words(args.command)
        kept: deque[dict[str, object]] = deque(maxlen=args.limit)
        unreadable = 0
        for entry in read_entries(path):
            if entry is None or not _entry_writable(entry):
                unreadable += 1
                continue
            if wanted is not None and not command_matches(entry.get("command"), wanted):
                continue
            if args.trace_id is not None and entry.get("trace_id") != args.trace_id:
                continue
            if since is not None and ((when := entry_time(entry)) is None or when < since):
                continue
            # Redacted again: a line may predate the declaration that made a field secret.
            # An entry is this command's data, written whole, never cut (#584, #598)
            cleaned = scrub("", entry, cut=False)
            assert isinstance(cleaned, dict)
            kept.append(cleaned)
        if unreadable:
            ctx.warn(
                AUDIT_LINES_UNREADABLE,
                f"{unreadable} lines of the audit log can't be read or written: not JSON "
                f"objects, or nested more than {MAX_OUTPUT_DEPTH} arrays and objects deep; "
                "they were skipped",
                count=unreadable,
                path=str(path),
            )
        yield from kept


def _entry_writable(entry: dict[str, object]) -> bool:
    """Whether a stored entry nests no deeper than treaty writes, ``MAX_OUTPUT_DEPTH``: a
    deeper one has no JSON form (#690). Walked with a stack, not by recursion, so a line
    nested thousands deep ends the walk, not the run"""
    stack: list[tuple[object, int]] = [(entry, 0)]
    while stack:
        value, depth = stack.pop()
        if isinstance(value, (dict, list)):
            if depth >= MAX_OUTPUT_DEPTH:
                return False
            items = value.values() if isinstance(value, dict) else value
            stack.extend((item, depth + 1) for item in items)
    return True


@dataclass(frozen=True, slots=True)
class CompletionArgs:
    shell: Literal["bash", "zsh"] = Arg(description="The shell to complete in")


@dataclass(frozen=True, slots=True)
class Completion:
    shell: str
    script: str
    """Source it, or save it where the shell loads completions"""


def register_completion(app: App) -> None:
    source = f"source <({app.name} completion bash --format plain)"
    saved = f"{app.name} completion zsh --format plain > ~/.zfunc/_{app.name}"

    @app.command(
        COMPLETION_PATH.value,
        description="Print a shell completion script generated from the manifest: commands, "
        "flags, and the values of enum and path arguments; --format plain prints the script "
        "alone",
        danger_level="safe",
        exit_codes=(),
        renderers={Format.PLAIN: lambda data: data["script"]},
        examples=[
            ("Complete in this bash session", source),
            ("Install for zsh, with ~/.zfunc on fpath", saved),
        ],
    )
    def completion(args: CompletionArgs, ctx: Ctx) -> Completion:
        shell = Shell(args.shell)
        built = tree(app.manifest(), app._groups)
        return Completion(shell.value, script(app.name, app.version, built, shell))


REGISTER: Mapping[CommandPath, Callable[[App], None]] = {
    DOCTOR_PATH: register_doctor,
    CLEANUP_PATH: register_cleanup,
    STATUS_PATH: register_status,
    GENERATE_SKILLS_PATH: register_generate_skills,
    MCP_VALIDATE_PATH: register_mcp_validate,
    COMPLETION_PATH: register_completion,
    CHANGELOG_PATH: register_changelog,
    AUDIT_LOG_PATH: register_audit_log,
}
"""What builds each built-in an app command of the same name replaces (13-D1)"""
