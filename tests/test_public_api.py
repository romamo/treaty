"""The frozen public surface (docs/api.md): a change here fails CI until the snapshot in
``tests/data/public_api.json`` is updated on purpose, with a changelog entry.

Regenerate after a deliberate change with
``uv run python tests/test_public_api.py > tests/data/public_api.json``.

The snapshot is also compared with ``tests/data/public_api.released.json``, the snapshot as
of the last stable release: a removed or changed entry fails unless the changelog since that
release has a ``### Breaking`` entry. Refresh the baseline after a stable release X.Y.Z with
``uv run python tests/test_public_api.py --released X.Y.Z``, which reads tag vX.Y.Z.
"""

import ast
import dataclasses
import enum
import inspect
import io
import json
import re
import subprocess
import sys
import types
from collections.abc import Callable, Iterable
from importlib.metadata import version
from pathlib import Path
from typing import Literal

import pytest

import treaty
from treaty import App, Ctx, Group, NoArgs
from treaty._env import KNOWN, UNPREFIXED
from treaty._envelope import Envelope, ErrorDetail, Meta, WarningDetail

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "tests" / "data" / "public_api.json"
RELEASED = ROOT / "tests" / "data" / "public_api.released.json"
CHANGELOG = ROOT / "CHANGELOG.md"
FRAGMENTS = ROOT / "changelog.d"


def _signature(obj: object) -> str:
    # Windows prints the address in upper case
    return re.sub(r" at 0x[0-9a-fA-F]+", "", str(inspect.signature(obj)))  # type: ignore[arg-type]


def _export(name: str) -> dict[str, object]:
    obj = getattr(treaty, name)
    if isinstance(obj, types.GenericAlias):
        return {"kind": "alias", "value": repr(obj)}
    if isinstance(obj, type) and issubclass(obj, enum.Enum):
        return {"kind": "enum", "members": [m.name for m in obj]}
    if isinstance(obj, type):
        public = sorted(
            n
            for n, v in vars(obj).items()
            if not n.startswith("_") and (callable(v) or isinstance(v, property))
        )
        entry: dict[str, object] = {"kind": "class", "methods": public}
        if dataclasses.is_dataclass(obj):
            entry["fields"] = [
                f.name for f in dataclasses.fields(obj) if not f.name.startswith("_")
            ]
        return entry
    if callable(obj):
        return {"kind": "function", "signature": _signature(obj)}
    return {"kind": type(obj).__name__}


def _keywords(fn: object) -> list[str]:
    return [
        p.name
        for p in inspect.signature(fn).parameters.values()  # type: ignore[arg-type]
        if p.name != "self"
    ]


def _sample_manifest() -> dict[str, object]:
    app = App("tool", version="1.0.0")

    @app.command("show", description="Show", danger_level="safe", exit_codes=())
    def show(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        return {}

    return app.manifest()


class _Init:
    def initialized(self, ctx: Ctx) -> bool:
        return True

    def run(self, ctx: Ctx) -> None:
        return None


class _Credentials:
    def active_scopes(self, ctx: Ctx) -> None:
        return None


class _Jobs:
    def status(self, job_id: str, ctx: Ctx) -> treaty.Job | None:
        return None

    def cancel(self, job_id: str, ctx: Ctx) -> treaty.Job | None:
        return None


def _builtins() -> dict[str, list[str]]:
    """Each built-in's path and its own flags (the global ones are ``manifest.flags``), of
    an app with every option that registers a built-in on, so none is left out (#480)"""
    app = App(
        "tool",
        version="1.0.0",
        schema_changelog=Path("schema-changelog.json"),
        mcp=treaty.McpServe(),
        init=_Init(),
        credentials=_Credentials(),
        jobs=_Jobs(),
    )
    commands = app.manifest()["commands"]
    assert isinstance(commands, dict)
    return {
        path: sorted(entry["flags"])
        for path, entry in sorted(commands.items())
        if entry.get("builtin") is True
    }


def _envelope_keys() -> list[str]:
    out = io.StringIO()
    App("tool", version="1.0.0").run(
        ["--version"], stdout=out, stderr=io.StringIO(), env={}, isatty=False
    )
    return sorted(json.loads(out.getvalue()))


# Framework codes, read from treaty's source (#479): a code is the ``code=`` keyword of any
# call, or the first argument of a warning call; a helper that passes its parameter on is
# followed to its callers

SOURCE = ROOT / "src" / "treaty"
_CODE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")
_WARNING_CALLS = frozenset({"WarningDetail", "warn", "_warn", "_warn_sink"})
type CodeKind = Literal["error", "warning"]
type Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclasses.dataclass(frozen=True)
class FrameworkCodes:
    """The codes a scan of the source finds, and the call sites whose code it can't read"""

    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    opaque: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class _Sink:
    """A parameter a callable passes on as a code: by keyword, or at a position too"""

    keyword: str
    position: int | None
    kind: CodeKind


@dataclasses.dataclass(frozen=True)
class _Call:
    module: str
    function: Function | None
    node: ast.Call


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _parameters(function: Function) -> tuple[list[str], list[str]]:
    """The positional parameters after ``self`` or ``cls``, and the keyword-only ones"""
    args = function.args
    positional = [p.arg for p in (*args.posonlyargs, *args.args)]
    if positional[:1] in (["self"], ["cls"]):
        positional = positional[1:]
    return positional, [p.arg for p in args.kwonlyargs]


def _string_constants(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in tree.body:
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        for target in targets:
            if (
                isinstance(target, ast.Name)
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                found[target.id] = value.value
    return found


class _CodeScan:
    def __init__(self, trees: dict[str, ast.Module]) -> None:
        own = {module: _string_constants(tree) for module, tree in trees.items()}
        self.constants = {module: dict(found) for module, found in own.items()}
        for module, tree in trees.items():
            for node in tree.body:
                if not isinstance(node, ast.ImportFrom) or node.module is None:
                    continue
                source = node.module.removeprefix("treaty.") if node.level == 0 else node.module
                for alias in node.names:
                    if alias.name in own.get(source, {}):
                        self.constants[module][alias.asname or alias.name] = own[source][alias.name]
        self.calls: list[_Call] = []
        self.owners: dict[int, str] = {}
        for module, tree in trees.items():
            self._index(tree, module, None, None)
        self.sinks: dict[str, set[_Sink]] = {
            name: {_Sink("code", 0, "warning")} for name in _WARNING_CALLS
        }
        self.codes: dict[CodeKind, set[str]] = {"error": set(), "warning": set()}
        self.opaque: set[str] = set()

    def _index(
        self, node: ast.AST, module: str, function: Function | None, cls: str | None
    ) -> None:
        for child in ast.iter_child_nodes(node):
            inner, owner = function, cls
            if isinstance(child, ast.ClassDef):
                owner = child.name
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                inner, owner = child, None
                is_init = child.name == "__init__" and cls is not None
                self.owners[id(child)] = cls if is_init and cls is not None else child.name
            elif isinstance(child, ast.Call):
                self.calls.append(_Call(module, function, child))
            elif isinstance(child, ast.Assign) and any(
                isinstance(t, ast.Attribute)
                and t.attr == "code"
                and isinstance(t.value, ast.Name)
                and t.value.id == "self"
                for t in child.targets
            ):
                # ``self.code = code`` reads as a ``code=`` keyword, so a constructor that
                # takes the code positionally, as ``InputRequired`` does, is followed too
                store = ast.Call(ast.Name("self.code"), [], [ast.keyword("code", child.value)])
                self.calls.append(_Call(module, function, ast.copy_location(store, child)))
            self._index(child, module, inner, owner)

    def run(self) -> FrameworkCodes:
        while True:
            size = (sum(map(len, self.sinks.values())), *map(len, self.codes.values()))
            for call in self.calls:
                self._read(call)
            if (sum(map(len, self.sinks.values())), *map(len, self.codes.values())) == size:
                break
        return FrameworkCodes(
            tuple(sorted(self.codes["error"])),
            tuple(sorted(self.codes["warning"])),
            tuple(sorted(self.opaque)),
        )

    def _read(self, call: _Call) -> None:
        name = _callee(call.node)
        reads: list[tuple[str | None, ast.expr, CodeKind]] = []
        if name not in _WARNING_CALLS:
            reads += [(k.arg, k.value, "error") for k in call.node.keywords if k.arg == "code"]
        for sink in self.sinks.get(name or "", set()):
            keyword = next((k.value for k in call.node.keywords if k.arg == sink.keyword), None)
            if keyword is not None:
                reads.append((sink.keyword, keyword, sink.kind))
                continue
            args = call.node.args
            if (
                sink.position is not None
                and sink.position < len(args)
                and not any(isinstance(a, ast.Starred) for a in args[: sink.position + 1])
            ):
                reads.append((None, args[sink.position], sink.kind))
        for keyword_name, expr, kind in reads:
            found: set[str] = set()
            if not self._resolve(expr, call, kind, found):
                shown = ast.unparse(expr)
                argument = shown if keyword_name is None else f"{keyword_name}={shown}"
                self.opaque.add(f"{call.module}:{call.node.lineno}: {name}({argument})")
            for code in found:
                if not _CODE.fullmatch(code):
                    raise ValueError(
                        f"{call.module}:{call.node.lineno}: code {code!r} is not UPPER_SNAKE_CASE"
                    )
            self.codes[kind] |= found

    def _resolve(
        self, expr: ast.expr, call: _Call, kind: CodeKind, found: set[str], *, local: bool = True
    ) -> bool:
        """Add the codes ``expr`` can be to ``found``; False when part of it is opaque"""
        match expr:
            case ast.Constant(value=str() as value):
                found.add(value)
                return True
            case ast.Constant(value=None):
                return True
            case ast.IfExp(body=body, orelse=orelse):
                return all(
                    [self._resolve(e, call, kind, found, local=local) for e in (body, orelse)]
                )
            case ast.BoolOp(values=values):
                return all([self._resolve(e, call, kind, found, local=local) for e in values])
            case ast.Name(id=name) if name in self.constants[call.module]:
                found.add(self.constants[call.module][name])
                return True
            case ast.Name(id=name) if local and call.function is not None:
                return self._resolve_local(name, call, call.function, kind, found)
        return False

    def _resolve_local(
        self, name: str, call: _Call, function: Function, kind: CodeKind, found: set[str]
    ) -> bool:
        """A parameter makes the function a sink; an assignment is read, a tuple unpacking
        from the tuple literals of the same length in the function"""
        bound, resolved = False, True
        positional, keywords = _parameters(function)
        if name in positional or name in keywords:
            bound = True
            position = positional.index(name) if name in positional else None
            self.sinks.setdefault(self.owners[id(function)], set()).add(_Sink(name, position, kind))
        for node in ast.walk(function):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.For | ast.AsyncFor):
                targets = [node.target]
            for target in targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == name
                    and isinstance(node, ast.Assign)
                ):
                    bound = True
                    resolved = (
                        self._resolve(node.value, call, kind, found, local=False) and resolved
                    )
                elif isinstance(target, ast.Tuple):
                    names = [e.id if isinstance(e, ast.Name) else None for e in target.elts]
                    if name in names:
                        bound = True
                        self._tuple_items(function, call, names.index(name), len(names), found)
        return bound and resolved

    def _tuple_items(
        self, function: Function, call: _Call, index: int, length: int, found: set[str]
    ) -> None:
        for node in ast.walk(function):
            if not isinstance(node, ast.Tuple) or not isinstance(node.ctx, ast.Load):
                continue
            if len(node.elts) != length:
                continue
            item = node.elts[index]
            if isinstance(item, ast.Name) and item.id in self.constants[call.module]:
                found.add(self.constants[call.module][item.id])
            elif (
                isinstance(item, ast.Constant)
                and isinstance(item.value, str)
                and _CODE.fullmatch(item.value)
            ):
                found.add(item.value)


def framework_codes(source: Path) -> FrameworkCodes:
    """Every error and warning code the modules in ``source`` emit"""
    trees = {
        path.stem: ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for path in sorted(source.glob("*.py"))
    }
    return _CodeScan(trees).run()


def inventory() -> dict[str, object]:
    """Every name, keyword, wire key, exit code, and env var 1.0 covers by semver"""
    manifest = _sample_manifest()
    commands = manifest["commands"]
    assert isinstance(commands, dict)
    codes = framework_codes(SOURCE)
    return {
        "exports": {name: _export(name) for name in sorted(treaty.__all__)},
        "keywords": {
            "App": _keywords(App.__init__),
            "App.command": _keywords(App.command),
            "App.format": _keywords(App.format),
            "App.run": _keywords(App.run),
            "Group.command": ["name", "**App.command"],
            "Flag": _keywords(treaty.Flag),
            "Arg": _keywords(treaty.Arg),
            "Deprecated": _keywords(treaty.Deprecated),
        },
        "envelope": {
            "keys": _envelope_keys(),
            "meta": [f.name for f in dataclasses.fields(Meta)],
            "error": [
                f.name for f in dataclasses.fields(ErrorDetail) if not f.name.startswith("_")
            ],
            "warning": [f.name for f in dataclasses.fields(WarningDetail)],
            "fields": [f.name for f in dataclasses.fields(Envelope) if not f.name.startswith("_")],
        },
        "manifest": {
            "keys": sorted(manifest),
            "command_entry": sorted(commands["show"]),
            "flags": sorted(manifest["flags"]),  # type: ignore[arg-type]
        },
        "builtins": _builtins(),
        "exit_codes": {m.name: int(m) for m in treaty.FrameworkCode},
        "error_codes": list(codes.errors),
        "warning_codes": list(codes.warnings),
        "env": {
            "prefixed": sorted(v.key.upper() for v in KNOWN),
            "unprefixed": sorted(UNPREFIXED),
        },
        "group_methods": sorted(n for n in vars(Group) if not n.startswith("_")),
    }


def test_the_public_surface_matches_the_frozen_snapshot() -> None:
    assert inventory() == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_manifest_framework_version_is_treatys_version_not_the_apps() -> None:
    assert _sample_manifest()["framework_version"] == version("treaty")


# The released baseline: a removed or changed entry needs a Breaking changelog entry (#464)

_VERSION = re.compile(r"\d+\.\d+\.\d+")
_UNRELEASED = "## [Unreleased]"


@dataclasses.dataclass(frozen=True)
class Change:
    """One difference between the released snapshot and the current one"""

    kind: Literal["added", "removed", "changed"]
    path: str

    def __str__(self) -> str:
        return f"{self.kind}: {self.path}"


def _scalars(value: list[object]) -> bool:
    return all(isinstance(item, str | int) for item in value)


type ParamKind = Literal[
    "positional_only", "positional_or_keyword", "keyword_only", "var_positional", "var_keyword"
]
_POSITIONAL = ("positional_only", "positional_or_keyword")
_NAME = re.compile(r"[A-Za-z_]\w*")
_CLOSE = {"[": "]", "(": ")", "{": "}", "<": ">"}


@dataclasses.dataclass(frozen=True)
class Param:
    """One parameter of a signature string, as ``inspect.signature`` prints it"""

    name: str
    kind: ParamKind
    annotation: str | None
    default: str | None


@dataclasses.dataclass(frozen=True)
class Signature:
    params: tuple[Param, ...]
    returns: str | None


def _split_top(text: str, sep: str | None) -> list[str]:
    """Split ``text`` at each ``sep`` outside quotes and brackets; with ``sep`` None, split
    once after the bracket that ``text`` opens with closes"""
    parts: list[str] = []
    stack: list[str] = []
    quote: str | None = None
    start = i = 0
    while i < len(text):
        char = text[i]
        if quote is not None:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in _CLOSE:
            stack.append(_CLOSE[char])
        elif char in _CLOSE.values():
            if not stack or stack.pop() != char:
                raise ValueError(f"unbalanced {char!r} in {text!r}")
            if sep is None and not stack:
                return [text[: i + 1], text[i + 1 :]]
        elif sep is not None and not stack and text.startswith(sep, i):
            parts.append(text[start:i])
            i += len(sep)
            start = i
            continue
        i += 1
    if quote is not None or stack or sep is None:
        raise ValueError(f"unclosed quote or bracket in {text!r}")
    parts.append(text[start:])
    return parts


def parse_signature(text: str) -> Signature:
    """Parse a snapshot's signature string; raise ValueError on a form it doesn't know"""
    if not text.startswith("("):
        raise ValueError(f"a signature starts with '(': {text!r}")
    params_text, rest = _split_top(text, None)
    inner = params_text[1:-1]
    if rest == "":
        returns = None
    elif rest.startswith(" -> ") and rest[4:]:
        returns = rest[4:]
    else:
        raise ValueError(f"unexpected text after the parameters: {text!r}")
    params: list[Param] = []
    kind: ParamKind = "positional_or_keyword"
    pieces = _split_top(inner, ", ") if inner else []
    if "/" in pieces:
        kind = "positional_only"
    for piece in pieces:
        if piece == "/":
            kind = "positional_or_keyword"
            continue
        if piece == "*":
            kind = "keyword_only"
            continue
        stars = len(piece) - len(piece.lstrip("*"))
        name_match = _NAME.match(piece, stars)
        if stars > 2 or name_match is None:
            raise ValueError(f"cannot parse parameter {piece!r} of {text!r}")
        name, tail = name_match.group(), piece[name_match.end() :]
        annotation: str | None = None
        default: str | None = None
        if tail.startswith(": "):
            annotated = _split_top(tail[2:], " = ")
            if len(annotated) > 2 or not all(annotated):
                raise ValueError(f"cannot parse parameter {piece!r} of {text!r}")
            annotation = annotated[0]
            default = annotated[1] if len(annotated) == 2 else None
        elif tail.startswith("=") and tail[1:]:
            default = tail[1:]
        elif tail:
            raise ValueError(f"cannot parse parameter {piece!r} of {text!r}")
        if stars and default is not None:
            raise ValueError(f"a variadic parameter has no default: {piece!r} of {text!r}")
        if stars == 1:
            params.append(Param(name, "var_positional", annotation, None))
            kind = "keyword_only"
        elif stars == 2:
            params.append(Param(name, "var_keyword", annotation, None))
        else:
            params.append(Param(name, kind, annotation, default))
    names = [param.name for param in params]
    if len(set(names)) != len(names):
        raise ValueError(f"a parameter name repeats in {text!r}")
    return Signature(tuple(params), returns)


def signature_change(released: str, current: str, path: str) -> list[Change]:
    """A new signature is an addition when every old parameter keeps its name, kind,
    position (a positional one), annotation, and default, every new one has a default or
    is variadic, and the return annotation stays; anything else is a change"""
    before, now = parse_signature(released), parse_signature(current)
    by_name = {param.name: param for param in now.params}
    positions_before = [p.name for p in before.params if p.kind in _POSITIONAL]
    positions_now = [p.name for p in now.params if p.kind in _POSITIONAL]
    compatible = (
        before.returns == now.returns
        and all(by_name.get(param.name) == param for param in before.params)
        and positions_now[: len(positions_before)] == positions_before
    )
    old_names = {param.name for param in before.params}
    added = [param for param in now.params if param.name not in old_names]
    if not compatible or any(
        param.default is None and param.kind not in ("var_positional", "var_keyword")
        for param in added
    ):
        return [Change("changed", path)]
    return [Change("added", f"{path}({param.name})") for param in added]


def _live_field_has_default(export: str, field: str) -> bool:
    fields = {f.name: f for f in dataclasses.fields(getattr(treaty, export))}
    found = fields[field]
    return (
        found.default is not dataclasses.MISSING or found.default_factory is not dataclasses.MISSING
    )


type HasDefault = Callable[[str, str], bool]
_FIELDS = re.compile(r"exports/(?P<export>[^/]+)/fields")


def fields_change(
    released: list[object], current: list[object], path: str, export: str, has_default: HasDefault
) -> list[Change]:
    """A dataclass's fields: a removed one is removed, a new one appended after the kept
    ones with a default is added, and anything else (a new field without a default, one
    inserted among the kept ones, a reorder) is a change"""
    changes = [Change("removed", f"{path}[{item}]") for item in released if item not in current]
    kept = [item for item in released if item in current]
    if current[: len(kept)] != kept:
        return [*changes, Change("changed", f"{path} (order)")]
    for item in current[len(kept) :]:
        if has_default(export, str(item)):
            changes.append(Change("added", f"{path}[{item}]"))
        else:
            changes.append(Change("changed", f"{path}[{item}] (new field without a default)"))
    return changes


_KEYWORDS = re.compile(r"keywords/(?P<owner>[^/]+)")
_KEYWORD_TARGETS: dict[str, Callable[..., object]] = {
    "App": App.__init__,
    "App.command": App.command,
    "App.format": App.format,
    "App.run": App.run,
    "Flag": treaty.Flag,
    "Arg": treaty.Arg,
    "Deprecated": treaty.Deprecated,
}
_POSITIONAL_KINDS = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
_VARIADIC_KINDS = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)


def keywords_change(
    released: list[object], current: list[object], path: str, owner: str
) -> list[Change]:
    """A keyword list holds names only, so a new one is read from the live signature: it is
    added when it has a default or is variadic and, if positional, comes after every kept
    positional; a new required one or one inserted among the positionals is a change"""
    changes = [Change("removed", f"{path}[{item}]") for item in released if item not in current]
    if [i for i in released if i in current] != [i for i in current if i in released]:
        changes.append(Change("changed", f"{path} (order)"))
    new = [item for item in current if item not in released]
    if not new:
        return changes
    if owner not in _KEYWORD_TARGETS:
        raise ValueError(f"{path}: no live callable to read the new keywords from")
    params = inspect.signature(_KEYWORD_TARGETS[owner]).parameters
    order = list(params)
    last_kept = max(
        (
            order.index(p.name)
            for p in params.values()
            if p.name in released and p.kind in _POSITIONAL_KINDS
        ),
        default=-1,
    )
    for item in new:
        param = params[str(item)]
        if param.default is inspect.Parameter.empty and param.kind not in _VARIADIC_KINDS:
            changes.append(Change("changed", f"{path}[{item}] (new parameter without a default)"))
        elif param.kind in _POSITIONAL_KINDS and order.index(param.name) < last_kept:
            changes.append(Change("changed", f"{path}[{item}] (positional parameter inserted)"))
        else:
            changes.append(Change("added", f"{path}[{item}]"))
    return changes


def snapshot_changes(
    released: object,
    current: object,
    path: str = "",
    *,
    has_default: HasDefault = _live_field_has_default,
) -> list[Change]:
    """Sort each difference: a key or list item only in ``current`` is added, one only in
    ``released`` is removed, and a different value or a new order of the kept items is
    changed; a signature and a dataclass's fields are compared item by item, so a
    compatible extension is added"""
    if isinstance(released, dict) and isinstance(current, dict):
        changes: list[Change] = []
        for key in sorted(released.keys() | current.keys()):
            where = f"{path}/{key}" if path else str(key)
            if key not in current:
                changes.append(Change("removed", where))
            elif key not in released:
                changes.append(Change("added", where))
            else:
                changes += snapshot_changes(
                    released[key], current[key], where, has_default=has_default
                )
        return changes
    if released == current and type(released) is type(current):
        return []
    if path.endswith("/signature") and isinstance(released, str) and isinstance(current, str):
        return signature_change(released, current, path)
    if (
        isinstance(released, list)
        and isinstance(current, list)
        and _scalars(released)
        and _scalars(current)
    ):
        fields = _FIELDS.fullmatch(path)
        if fields is not None:
            return fields_change(released, current, path, fields["export"], has_default)
        keywords = _KEYWORDS.fullmatch(path)
        if keywords is not None:
            return keywords_change(released, current, path, keywords["owner"])
        changes = [Change("removed", f"{path}[{item}]") for item in released if item not in current]
        changes += [Change("added", f"{path}[{item}]") for item in current if item not in released]
        kept_before = [item for item in released if item in current]
        kept_now = [item for item in current if item in released]
        if kept_before != kept_now:
            changes.append(Change("changed", f"{path} (order)"))
        return changes
    return [Change("changed", path)]


def has_breaking_entry(text: str) -> bool:
    """Whether ``text`` holds an entry under a ``### Breaking`` heading, read as the release
    bot's major bump reads one: a ``- `` or ``* `` line after the heading"""
    heading: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            heading = None
        elif line.startswith("### "):
            heading = line[4:].strip()
        elif line.startswith(("- ", "* ")) and heading == "Breaking":
            return True
    return False


def changelog_since(changelog: str, released: str) -> str:
    """CHANGELOG.md's text from ``## [Unreleased]`` down to the heading of ``released``:
    what is unreleased, and any pre-release newer than the baseline. A stable release newer
    than it makes the baseline stale: the unreleased section alone is left (#481)"""
    lines = changelog.splitlines()
    starts = [i for i, line in enumerate(lines) if line.rstrip() == _UNRELEASED]
    if len(starts) != 1:
        raise ValueError(f"CHANGELOG.md needs exactly one {_UNRELEASED!r} heading")
    ends = [i for i, line in enumerate(lines) if line.startswith(f"## [{released}] - ")]
    if len(ends) != 1 or ends[0] < starts[0]:
        raise ValueError(
            f"CHANGELOG.md needs one '## [{released}] - ' heading below {_UNRELEASED!r}, "
            "the release tests/data/public_api.released.json names"
        )
    if newest_release_after(changelog, released) is not None:
        # a stale baseline: a shipped release's Breaking entry excuses nothing (#481)
        ends = [next(i for i in range(starts[0] + 1, ends[0] + 1) if lines[i].startswith("## "))]
    return "\n".join(lines[starts[0] : ends[0]])


_RELEASE_HEADING = re.compile(r"## \[(?P<version>[^\]]*)\] - \d{4}-\d{2}-\d{2}")
_RELEASE_VERSION = re.compile(r"(?P<stable>\d+\.\d+\.\d+)(?:(?:a|b|rc)\d+)?(?:\.dev\d+)?")


def _version_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


def newest_release_after(changelog: str, released: str) -> str | None:
    """The newest stable release CHANGELOG.md has a heading for, when it is newer than
    ``released``, the baseline's version, so the baseline is stale; else None. A
    pre-release heading (``aN``, ``bN``, ``rcN``, ``.devN``) is no stable release, and a
    ``## `` heading in neither form fails rather than being skipped"""
    newest, found = _version_key(released), None
    for line in changelog.splitlines():
        heading = line.rstrip()
        if not heading.startswith("## ") or heading == _UNRELEASED:
            continue
        match = _RELEASE_HEADING.fullmatch(heading)
        version = None if match is None else _RELEASE_VERSION.fullmatch(match["version"])
        if match is None or version is None:
            raise ValueError(
                f"CHANGELOG.md: {heading!r} is not a release heading '## [X.Y.Z] - YYYY-MM-DD', "
                "with an aN, bN, rcN, or .devN pre-release suffix allowed"
            )
        stable = version["stable"]
        if stable == match["version"] and _version_key(stable) > newest:
            newest, found = _version_key(stable), stable
    return found


def stale_baseline_note(changelog: str, released: str) -> str:
    """The failure's note when the baseline is stale: the newest release and the one command
    that refreshes the baseline from its tag; empty when the baseline is current"""
    newest = newest_release_after(changelog, released)
    if newest is None:
        return ""
    return (
        f"The baseline is treaty {released}, older than release {newest}, so the Breaking "
        "entries of the releases it lacks excuse nothing. If a release removed these, "
        "refresh the baseline: git fetch --tags origin, then "
        f"uv run python tests/test_public_api.py --released {newest}\n"
    )


def unexcused_changes(changes: list[Change], changelog: Iterable[str]) -> list[Change]:
    """The removed and changed entries, unless a changelog text has a Breaking entry"""
    breaking = [change for change in changes if change.kind != "added"]
    if breaking and any(has_breaking_entry(text) for text in changelog):
        return []
    return breaking


def _released() -> tuple[str, dict[str, object]]:
    baseline = json.loads(RELEASED.read_text(encoding="utf-8"))
    if not isinstance(baseline, dict) or sorted(baseline) != ["snapshot", "version"]:
        raise ValueError(f"{RELEASED.name} must be an object with 'snapshot' and 'version'")
    released, snapshot = baseline["version"], baseline["snapshot"]
    if not isinstance(released, str) or not _VERSION.fullmatch(released):
        raise ValueError(f"{RELEASED.name}: version {released!r} is not X.Y.Z")
    if not isinstance(snapshot, dict):
        raise ValueError(f"{RELEASED.name}: snapshot is not an object")
    return released, snapshot


def _changelog_texts(released: str) -> list[str]:
    since = changelog_since(CHANGELOG.read_text(encoding="utf-8"), released)
    fragments = sorted(p for p in FRAGMENTS.glob("*.md") if p.name != "README.md")
    return [since, *(p.read_text(encoding="utf-8") for p in fragments)]


def test_a_removed_or_changed_public_entry_needs_a_breaking_changelog_entry() -> None:
    released, baseline = _released()
    current = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    failing = unexcused_changes(snapshot_changes(baseline, current), _changelog_texts(released))
    assert not failing, (
        f"tests/data/public_api.json removes or changes {len(failing)} public API "
        f"entries treaty {released} released:\n"
        + "".join(f"  {change}\n" for change in failing)
        + stale_baseline_note(CHANGELOG.read_text(encoding="utf-8"), released)
        + "Restore them, or, if the break is meant, add a changelog.d/<issue>-<slug>.md "
        "fragment with a '### Breaking' entry saying how to migrate, so the release bumps "
        "the major version (docs/api.md)"
    )


_APP: dict[str, object] = {"kind": "class", "methods": ["command", "run"]}
_RUN: dict[str, object] = {"kind": "function", "signature": "(argv=None)"}
_BASE: dict[str, object] = {
    "exports": {"App": _APP, "run": _RUN},
    "exit_codes": {"OK": 0, "ARG_ERROR": 2},
}
_BREAKING = "### Breaking\n\n- `App.run` is gone: call `App.call` (#1)\n"
_FRAGMENT_TEXTS: list[tuple[str, ...]] = [(), ("### Added\n\n- `App.call` (#1)\n",)]


def _with(**exports: object) -> dict[str, object]:
    return {**_BASE, "exports": {"App": _APP, "run": _RUN, **exports}}


def test_an_added_name_passes_without_a_breaking_entry() -> None:
    current = _with(Group={"kind": "class", "methods": ["command"]})
    changes = snapshot_changes(_BASE, current)
    assert changes == [Change("added", "exports/Group")]
    assert unexcused_changes(changes, []) == []


def test_an_added_method_or_keyword_passes_without_a_breaking_entry() -> None:
    current = _with(App={"kind": "class", "methods": ["call", "command", "run"]})
    changes = snapshot_changes(_BASE, current)
    assert changes == [Change("added", "exports/App/methods[call]")]
    assert unexcused_changes(changes, []) == []


@pytest.mark.parametrize(
    "current",
    [
        pytest.param({**_BASE, "exports": {"App": _APP}}, id="export"),
        pytest.param(_with(App={"kind": "class", "methods": ["command"]}), id="method"),
    ],
)
@pytest.mark.parametrize("fragments", _FRAGMENT_TEXTS)
def test_a_removed_name_fails_without_a_breaking_entry(
    current: dict[str, object], fragments: tuple[str, ...]
) -> None:
    failing = unexcused_changes(snapshot_changes(_BASE, current), fragments)
    assert [change.kind for change in failing] == ["removed"]


@pytest.mark.parametrize(
    "current",
    [
        pytest.param(_with(run={"kind": "function", "signature": "(argv)"}), id="signature"),
        pytest.param({**_BASE, "exit_codes": {"OK": 0, "ARG_ERROR": 3}}, id="exit-code"),
        pytest.param(_with(App={"kind": "class", "methods": ["run", "command"]}), id="order"),
        pytest.param(_with(run={"kind": "class", "methods": []}), id="kind"),
    ],
)
@pytest.mark.parametrize("fragments", _FRAGMENT_TEXTS)
def test_a_changed_entry_fails_without_a_breaking_entry(
    current: dict[str, object], fragments: tuple[str, ...]
) -> None:
    failing = unexcused_changes(snapshot_changes(_BASE, current), fragments)
    assert failing
    assert {change.kind for change in failing} <= {"changed", "removed"}


_SIGNATURE = "(name: 'str', /, flag: 'bool' = False, *, fix: 'str', note: 'str | None' = None)"


@pytest.mark.parametrize(
    ("current", "added"),
    [
        pytest.param(_SIGNATURE, [], id="same"),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, fix: 'str', note: 'str | None' = None, "
            "audit: 'bool' = True)",
            ["audit"],
            id="optional-keyword",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, extra: 'int' = 0, fix: 'str', "
            "note: 'str | None' = None)",
            ["extra"],
            id="optional-keyword-among-others",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, depth=1, *, fix: 'str', "
            "note: 'str | None' = None)",
            ["depth"],
            id="optional-positional-appended",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *rest: 'str', fix: 'str', "
            "note: 'str | None' = None, **extra: 'object')",
            ["rest", "extra"],
            id="variadic",
        ),
    ],
)
def test_a_compatible_signature_extension_is_added(current: str, added: list[str]) -> None:
    changes = signature_change(_SIGNATURE, current, "exports/f/signature")
    assert changes == [Change("added", f"exports/f/signature({name})") for name in added]
    assert unexcused_changes(changes, []) == []


@pytest.mark.parametrize(
    "current",
    [
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, fix: 'str', note: 'str | None' = None, "
            "level: 'int')",
            id="new-required-keyword",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = True, *, fix: 'str', note: 'str | None' = None)",
            id="changed-default",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'int' = False, *, fix: 'str', note: 'str | None' = None)",
            id="changed-annotation",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, fix: 'str')", id="removed-parameter"
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, fixes: 'str', note: 'str | None' = None)",
            id="renamed-parameter",
        ),
        pytest.param(
            "(name: 'str', /, *, flag: 'bool' = False, fix: 'str', note: 'str | None' = None)",
            id="changed-kind",
        ),
        pytest.param(
            "(name: 'str', /, depth=1, flag: 'bool' = False, *, fix: 'str', "
            "note: 'str | None' = None)",
            id="positional-inserted",
        ),
        pytest.param(
            "(flag: 'bool' = False, /, name: 'str', *, fix: 'str', note: 'str | None' = None)",
            id="positional-reordered",
        ),
        pytest.param(
            "(name: 'str', /, flag: 'bool' = False, *, fix: 'str', note: 'str | None' = None) "
            "-> 'int'",
            id="changed-return",
        ),
    ],
)
def test_an_incompatible_signature_is_changed(current: str) -> None:
    changes = signature_change(_SIGNATURE, current, "exports/f/signature")
    assert changes == [Change("changed", "exports/f/signature")]
    assert unexcused_changes(changes, []) == changes
    assert unexcused_changes(changes, [_BREAKING]) == []


def test_a_signature_in_the_snapshot_is_compared_by_parameter() -> None:
    current = _with(run={"kind": "function", "signature": "(argv=None, *, env=None)"})
    changes = snapshot_changes(_BASE, current)
    assert changes == [Change("added", "exports/run/signature(env)")]
    assert unexcused_changes(changes, []) == []


@pytest.mark.parametrize(
    "text",
    [
        "argv",
        "(argv",
        "(argv) int",
        "(argv: 'int)",
        "(***argv)",
        "(1argv)",
        "(argv: int = )",
        "(*args=1)",
        "(argv, argv)",
        "(argv: 'Callable[[int], int]'",
    ],
)
def test_a_signature_the_parser_does_not_know_fails_loudly(text: str) -> None:
    with pytest.raises(ValueError):
        parse_signature(text)


def _signatures(snapshot: object) -> list[str]:
    assert isinstance(snapshot, dict)
    exports = snapshot["exports"]
    assert isinstance(exports, dict)
    return [entry["signature"] for entry in exports.values() if "signature" in entry]


@pytest.mark.parametrize("path", [SNAPSHOT, RELEASED], ids=["snapshot", "released"])
def test_every_signature_in_the_snapshots_parses(path: Path) -> None:
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    signatures = _signatures(snapshot.get("snapshot", snapshot))
    assert signatures
    for signature in signatures:
        parsed = parse_signature(signature)
        assert signature_change(signature, signature, "s") == []
        assert parsed.params or signature.startswith("()")


_DEFAULTS = {"summary": False, "count": True, "extra": True, "required": False}


def _has_default(export: str, field: str) -> bool:
    assert export == "Affects"
    return _DEFAULTS[field]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param(
            ["summary", "count", "extra"],
            [Change("added", "exports/Affects/fields[extra]")],
            id="appended-with-default",
        ),
        pytest.param(
            ["summary", "count", "required"],
            [Change("changed", "exports/Affects/fields[required] (new field without a default)")],
            id="appended-required",
        ),
        pytest.param(
            ["summary", "extra", "count"],
            [Change("changed", "exports/Affects/fields (order)")],
            id="inserted-among-kept",
        ),
        pytest.param(
            ["count", "summary"],
            [Change("changed", "exports/Affects/fields (order)")],
            id="reordered",
        ),
        pytest.param(
            ["summary"], [Change("removed", "exports/Affects/fields[count]")], id="removed"
        ),
    ],
)
def test_a_dataclass_field_is_added_only_appended_with_a_default(
    fields: list[str], expected: list[Change]
) -> None:
    released = {"exports": {"Affects": {"kind": "class", "fields": ["summary", "count"]}}}
    current = {"exports": {"Affects": {"kind": "class", "fields": fields}}}
    assert snapshot_changes(released, current, has_default=_has_default) == expected


def _live_keywords(owner: str) -> list[object]:
    keywords = inventory()["keywords"]
    assert isinstance(keywords, dict)
    return list(keywords[owner])


def _without(owner: str, name: str) -> dict[str, object]:
    return {"keywords": {owner: [k for k in _live_keywords(owner) if k != name]}}


@pytest.mark.parametrize(
    ("owner", "name", "kind"),
    [
        pytest.param("App.command", "requires_person", "added", id="defaulted-keyword-only"),
        pytest.param("App.command", "description", "changed", id="required-keyword-only"),
        pytest.param("App", "version", "changed", id="required-constructor-keyword"),
        pytest.param("Deprecated", "replacement", "changed", id="positional-inserted"),
        pytest.param("Deprecated", "removed_in", "added", id="positional-appended"),
    ],
)
def test_a_new_keyword_is_added_only_with_a_default_after_the_kept_positionals(
    owner: str, name: str, kind: str
) -> None:
    current = {"keywords": {owner: _live_keywords(owner)}}
    changes = snapshot_changes(_without(owner, name), current)
    assert [change.kind for change in changes] == [kind]
    assert name in changes[0].path


def test_a_new_keyword_without_a_live_callable_fails_loudly() -> None:
    released = {"keywords": {"Group.command": ["name", "**App.command"]}}
    current = {"keywords": {"Group.command": ["name", "extra", "**App.command"]}}
    with pytest.raises(ValueError, match="no live callable"):
        snapshot_changes(released, current)


def test_a_live_dataclass_field_default_is_read_from_treaty() -> None:
    fields = {f.name: f for f in dataclasses.fields(treaty.Affects)}
    for name, found in fields.items():
        expected = (
            found.default is not dataclasses.MISSING
            or found.default_factory is not dataclasses.MISSING
        )
        assert _live_field_has_default("Affects", name) is expected


@pytest.mark.parametrize(
    "current",
    [
        pytest.param(_with(App={"kind": "class", "methods": ["command"]}), id="removed"),
        pytest.param(_with(run={"kind": "function", "signature": "(argv)"}), id="changed"),
    ],
)
@pytest.mark.parametrize(
    "changelog",
    [
        pytest.param(("## [Unreleased]\n\n" + _BREAKING,), id="unreleased"),
        pytest.param(("", _BREAKING), id="fragment"),
        pytest.param(("", "### Breaking\n\n* `App.run` is gone (#1)\n"), id="star"),
    ],
)
def test_a_removed_or_changed_entry_passes_with_a_breaking_entry(
    current: dict[str, object], changelog: tuple[str, ...]
) -> None:
    changes = snapshot_changes(_BASE, current)
    assert changes
    assert unexcused_changes(changes, changelog) == []


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("### Breaking\n\n", id="heading-without-entry"),
        pytest.param("#### Breaking\n\n- x\n", id="h4"),
        pytest.param("### Breaking changes\n\n- x\n", id="other-heading"),
        pytest.param("### Breaking\n\n## [1.0.0] - 2026-11-03\n\n- x\n", id="next-section"),
        pytest.param("### Fixed\n\n- Breaking: x\n", id="word-in-entry"),
    ],
)
def test_only_an_entry_under_a_breaking_heading_counts(text: str) -> None:
    assert not has_breaking_entry(text)


_CHANGELOG = """# Changelog

## [Unreleased]

### Added

- x (#3)

## [2.0.0] - 2026-12-01

### Breaking

- y (#2)

## [1.1.0] - 2026-11-07

### Breaking

- z (#1)
"""


def test_the_changelog_since_a_stale_baseline_holds_no_shipped_release() -> None:
    assert has_breaking_entry(changelog_since(_CHANGELOG, "2.0.0")) is False
    assert has_breaking_entry(changelog_since(_CHANGELOG, "1.1.0")) is False


@pytest.mark.parametrize("released", ["3.0.0", "1.1"])
def test_a_baseline_release_missing_from_the_changelog_is_an_error(released: str) -> None:
    with pytest.raises(ValueError, match=re.escape(f"## [{released}] - ")):
        changelog_since(_CHANGELOG, released)


def test_the_baseline_names_a_stable_release() -> None:
    released, snapshot = _released()
    assert _VERSION.fullmatch(released)
    assert set(snapshot) == set(inventory())


# A stale baseline: once a stable release newer than the baseline ships, its Breaking
# entries excuse nothing; only the unreleased section and the fragments do (#481)

_REMOVED = _with(App={"kind": "class", "methods": ["command"]})
_NEWER = _CHANGELOG.replace(
    "## [2.0.0] - 2026-12-01",
    "## [2.1.0] - 2026-12-03\n\n### Fixed\n\n- w (#4)\n\n## [2.0.0] - 2026-12-01",
)


def test_a_stale_baseline_does_not_let_a_shipped_breaking_entry_excuse_a_removal() -> None:
    changes = snapshot_changes(_BASE, _REMOVED)
    assert changes
    assert unexcused_changes(changes, [changelog_since(_CHANGELOG, "1.1.0")]) == changes
    assert unexcused_changes(changes, [changelog_since(_NEWER, "1.1.0")]) == changes


def test_the_same_removal_passes_once_the_baseline_is_refreshed() -> None:
    # the 2.0.0 snapshot already lacks what 2.0.0 removed
    changes = snapshot_changes(_REMOVED, _REMOVED)
    assert unexcused_changes(changes, [changelog_since(_CHANGELOG, "2.0.0")]) == []
    assert newest_release_after(_CHANGELOG, "2.0.0") is None


def test_a_stale_baseline_with_no_removal_passes() -> None:
    changes = snapshot_changes(_BASE, _with(Group={"kind": "class", "methods": ["command"]}))
    assert changes == [Change("added", "exports/Group")]
    assert unexcused_changes(changes, [changelog_since(_CHANGELOG, "1.1.0")]) == []


@pytest.mark.parametrize(
    ("changelog", "fragments"),
    [
        pytest.param(_CHANGELOG.replace("### Added", "### Breaking"), (), id="unreleased"),
        pytest.param(_CHANGELOG, (_BREAKING,), id="fragment"),
    ],
)
def test_a_stale_baseline_still_takes_an_unreleased_or_fragment_breaking_entry(
    changelog: str, fragments: tuple[str, ...]
) -> None:
    texts = [changelog_since(changelog, "1.1.0"), *fragments]
    assert unexcused_changes(snapshot_changes(_BASE, _REMOVED), texts) == []


def test_a_stale_baseline_failure_names_the_newest_release_and_the_refresh_command() -> None:
    assert newest_release_after(_NEWER, "1.1.0") == "2.1.0"
    note = stale_baseline_note(_NEWER, "1.1.0")
    assert "2.1.0" in note
    assert "uv run python tests/test_public_api.py --released 2.1.0" in note
    assert stale_baseline_note(_NEWER, "2.1.0") == ""


@pytest.mark.parametrize(
    "version", ["2.0.0rc1", "2.0.0a1", "2.0.0b2", "2.0.0.dev3", "2.0.0rc1.dev2"]
)
def test_a_prerelease_heading_does_not_make_the_baseline_stale(version: str) -> None:
    changelog = _CHANGELOG.replace("## [2.0.0] - ", f"## [{version}] - ")
    assert newest_release_after(changelog, "1.1.0") is None
    assert stale_baseline_note(changelog, "1.1.0") == ""
    assert has_breaking_entry(changelog_since(changelog, "1.1.0")) is True


@pytest.mark.parametrize(
    "heading",
    [
        "## [2.0] - 2026-12-01",
        "## [v2.0.0] - 2026-12-01",
        "## [2.0.0-rc1] - 2026-12-01",
        "## [2.0.0.post1] - 2026-12-01",
        "## [2.0.0] 2026-12-01",
        "## [2.0.0] - 2026-12",
        "## 2.0.0 - 2026-12-01",
    ],
)
def test_a_malformed_release_heading_fails_loudly(heading: str) -> None:
    changelog = _CHANGELOG.replace("## [2.0.0] - 2026-12-01", heading)
    with pytest.raises(ValueError, match=re.escape(heading)):
        changelog_since(changelog, "1.1.0")


# Framework error and warning codes are frozen by name (docs/api.md, #479)

_CODES: dict[str, object] = {
    **_BASE,
    "error_codes": ["LOCK_HELD", "SCHEMA_DRIFT_DETECTED"],
    "warning_codes": ["CWD_CHANGED", "GUI_SKIPPED"],
}


@pytest.mark.parametrize(
    ("current", "removed"),
    [
        pytest.param(
            {**_CODES, "error_codes": ["LOCK_HELD"]},
            "error_codes[SCHEMA_DRIFT_DETECTED]",
            id="error",
        ),
        pytest.param(
            {**_CODES, "warning_codes": ["CWD_CHANGED"]}, "warning_codes[GUI_SKIPPED]", id="warning"
        ),
    ],
)
def test_a_dropped_framework_code_needs_a_breaking_entry(
    current: dict[str, object], removed: str
) -> None:
    changes = snapshot_changes(_CODES, current)
    assert changes == [Change("removed", removed)]
    assert unexcused_changes(changes, []) == changes
    assert unexcused_changes(changes, ["", _BREAKING]) == []


def test_a_new_framework_code_passes_without_a_breaking_entry() -> None:
    current = {**_CODES, "error_codes": ["LOCK_HELD", "NEW_CODE", "SCHEMA_DRIFT_DETECTED"]}
    changes = snapshot_changes(_CODES, current)
    assert changes == [Change("added", "error_codes[NEW_CODE]")]
    assert unexcused_changes(changes, []) == []


def test_the_snapshot_lists_the_framework_codes_treaty_emits() -> None:
    snapshot = inventory()
    errors, warnings = snapshot["error_codes"], snapshot["warning_codes"]
    assert isinstance(errors, list) and isinstance(warnings, list)
    assert errors == sorted(set(errors)) and warnings == sorted(set(warnings))
    assert {
        "AUDIT_LOG_DISABLED",
        "HANDLER_CRASHED",
        "IDEMPOTENCY_KEY_REUSED",
        "INPUT_REQUIRED",
        "SCHEMA_DRIFT_DETECTED",
        "UNAUTHENTICATED",
    } <= set(errors)
    assert {"DEPRECATED", "FIELD_TRUNCATED", "GUI_SKIPPED", "UNTRUSTED_CONTENT"} <= set(warnings)


_SCANNED = {
    "_a.py": 'LOCK_HELD = "LOCK_HELD"\n',
    "_b.py": """from ._a import LOCK_HELD

DRIFT = "SCHEMA_DRIFT_DETECTED"


def fail(path, code):
    raise CliExit(NAME, path, code=code)


def run(ctx, flag):
    fail("p", "VIA_HELPER")
    fail("p", code="VIA_KEYWORD")
    ctx.warn("SOME_WARNING", "message")
    WarningDetail(code="DETAIL_WARNING", message="message")
    for code, what in [("FROM_TUPLE", 1)]:
        ctx.warn(code, what)
    if flag:
        raise CliExit(NAME, "x", code=LOCK_HELD)
    raise CliExit(NAME, "x", code=DRIFT if flag else ctx.code)
""",
}


def test_the_code_scan_follows_constants_helpers_and_tuples(tmp_path: Path) -> None:
    for name, text in _SCANNED.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    codes = framework_codes(tmp_path)
    assert codes.errors == ("LOCK_HELD", "SCHEMA_DRIFT_DETECTED", "VIA_HELPER", "VIA_KEYWORD")
    assert codes.warnings == ("DETAIL_WARNING", "FROM_TUPLE", "SOME_WARNING")
    assert codes.opaque == ("_b:19: CliExit(code=DRIFT if flag else ctx.code)",)


_STORED = """class Needed(BaseException):
    def __init__(self, code, message):
        self.code = code


def ask():
    raise Needed("INPUT_REQUIRED", "message")
"""


def test_the_code_scan_follows_a_code_a_constructor_stores(tmp_path: Path) -> None:
    (tmp_path / "_d.py").write_text(_STORED, encoding="utf-8")
    assert framework_codes(tmp_path).errors == ("INPUT_REQUIRED",)


def test_a_code_that_is_not_upper_snake_case_fails_the_scan(tmp_path: Path) -> None:
    (tmp_path / "_c.py").write_text('CliExit(NAME, "x", code="lower")\n', encoding="utf-8")
    with pytest.raises(ValueError, match="lower"):
        framework_codes(tmp_path)


# Built-in commands and their flags are part of the contract (#480)

_BUILTINS: dict[str, object] = {
    **_BASE,
    "builtins": {
        "cleanup": ["confirm-destructive", "dry-run", "validate-only"],
        "doctor": ["validate-only"],
    },
}


@pytest.mark.parametrize(
    ("builtins", "removed"),
    [
        pytest.param(
            {"cleanup": ["confirm-destructive", "dry-run", "validate-only"]},
            "builtins/doctor",
            id="builtin",
        ),
        pytest.param(
            {"cleanup": ["confirm-destructive", "validate-only"], "doctor": ["validate-only"]},
            "builtins/cleanup[dry-run]",
            id="flag",
        ),
    ],
)
def test_a_dropped_builtin_or_builtin_flag_needs_a_breaking_entry(
    builtins: dict[str, object], removed: str
) -> None:
    changes = snapshot_changes(_BUILTINS, {**_BUILTINS, "builtins": builtins})
    assert changes == [Change("removed", removed)]
    assert unexcused_changes(changes, []) == changes
    assert unexcused_changes(changes, ["", _BREAKING]) == []


def test_a_new_builtin_or_builtin_flag_passes_without_a_breaking_entry() -> None:
    builtins = {
        "cleanup": ["confirm-destructive", "dry-run", "scope", "validate-only"],
        "doctor": ["validate-only"],
        "status": ["validate-only"],
    }
    changes = snapshot_changes(_BUILTINS, {**_BUILTINS, "builtins": builtins})
    assert changes == [
        Change("added", "builtins/cleanup[scope]"),
        Change("added", "builtins/status"),
    ]
    assert unexcused_changes(changes, []) == []


def test_the_snapshot_lists_every_builtin_and_its_flags() -> None:
    snapshot = inventory()
    builtins, manifest = snapshot["builtins"], snapshot["manifest"]
    assert isinstance(builtins, dict) and isinstance(manifest, dict)
    always = {"cleanup", "completion", "doctor", "exec", "manifest", "status", "version"}
    optional = {"changelog", "check-permissions", "init", "job.cancel", "job.status", "mcp.serve"}
    assert always | optional <= set(builtins)
    assert {"confirm-destructive", "dry-run", "scope"} <= set(builtins["cleanup"])
    for flags in builtins.values():
        assert flags == sorted(set(flags))
        assert not set(flags) & set(manifest["flags"])


def _write_released_baseline(released: str) -> None:
    """Write the baseline from tag ``v<released>``'s snapshot"""
    if not _VERSION.fullmatch(released):
        raise SystemExit(f"--released takes a stable version X.Y.Z, not {released!r}")
    shown = subprocess.run(
        ["git", "show", f"v{released}:tests/data/public_api.json"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    baseline = {"snapshot": json.loads(shown.stdout), "version": released}
    RELEASED.write_text(json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    match sys.argv[1:]:
        case []:
            sys.stdout.write(json.dumps(inventory(), indent=2, sort_keys=True) + "\n")
        case ["--released", released]:
            _write_released_baseline(released)
        case _:
            raise SystemExit(
                "usage: test_public_api.py [--released X.Y.Z]: print the current snapshot, "
                "or write tests/data/public_api.released.json from tag vX.Y.Z"
            )
