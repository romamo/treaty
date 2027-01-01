"""JSON Schema draft-07 generation and JSON serialization, both dependency-free.

Supports the subset the framework needs: scalars, string or integer ``Literal``, string or
integer ``Enum``, ``X | None``, ``list[T]``, ``tuple[T, ...]``, fixed ``tuple[A, B]``,
``dict[str, T]``,
``object`` for unconstrained values, nested dataclasses, ``datetime``, ``date``,
``time``, and ``Decimal`` as strings, and ``bytes`` and ``Binary`` as a base64 wrapper.

An output schema (``output=True``) lists every key of a dataclass as required, since
every key is always written, and refuses a nullable collection: empty is ``[]`` or ``{}``,
never ``null`` (REQ-F-074). A dataclass that holds itself, such as a tree node, is a
``$ref`` to its ``$defs`` entry wherever it does (see ``_refs``); an argument type cannot.
"""

from __future__ import annotations

import base64
import contextvars
import dataclasses
import datetime as dt
import json
import math
import re
import types
import typing
from collections.abc import Sequence
from decimal import Decimal
from enum import Enum, Flag
from pathlib import Path
from typing import Any

from ._envelope import _MAX_DEPTH, CUT, MAX_NODES, UNPRINTABLE, NodeBudget, class_reads
from ._errors import RegistrationError, SchemaError
from ._flags import FLAG_META
from ._out import Binary, External, out_spec, union_of
from ._redact import REDACTED, key_name, secret_field, secret_name
from ._refs import DEFS_KEY, DEFS_PREFIX, defs_of, free_name, rename_refs, with_defs
from ._scalars import DATE_TEXT, DATETIME_TEXT, DECIMAL_TEXT, ScalarRegistry
from ._types import (
    is_dataclass_type,
    is_union,
    literal_kind,
    resolve_alias,
    strip_optional,
    type_hints,
    union_members,
    unsupported_union,
)

JsonSchema = dict[str, Any]


def schema_for(
    tp: object, scalars: ScalarRegistry, *, output: bool = False, ordered: bool = False
) -> JsonSchema:
    """Return a draft-07 schema fragment for a supported annotation; ``output`` for what a
    handler returns, rather than what a command accepts; ``ordered`` for the output of a
    command declared ``ordered=True``, where a field's ``Out(sort_key=)`` is published as
    ``x-sort-key``, so the array it sorts is not marked kept (#329)"""
    if output and _DEFS.get() is None:
        return _output_root(tp, scalars, ordered=ordered)
    tp = resolve_alias(tp)
    if tp is object or tp is Any:
        return {}
    if tp is types.NoneType:
        return {"type": "null"}
    base, optional = strip_optional(tp)
    if output and optional and typing.get_origin(base) in (list, tuple, dict):
        _nullable_collection(repr(tp), base)
    if is_union(base):
        schema = _union_schema(base, scalars, output)
    else:
        schema = _schema_for_base(base, scalars, output)
    if optional:
        return {"anyOf": [schema, {"type": "null"}]}
    return schema


def _union_schema(base: object, scalars: ScalarRegistry, output: bool) -> JsonSchema:
    """An output union whose members a tag field or their own keys tell apart, as
    ``oneOf``: exactly one member describes each value"""
    if not output:
        raise unsupported_union(base)
    members = union_of(base, scalars.adapters)
    return {"oneOf": [schema_for(m.tp, scalars, output=True) for m in members]}


def _nullable_collection(where: str, base: object) -> typing.NoReturn:
    empty = "dict" if typing.get_origin(base) is dict else "list"
    raise RegistrationError(
        f"{where}: an output collection is never null, since empty is [] or {{}}; drop "
        f"| None and write {base!r} = treaty.Out(default_factory={empty}) (REQ-F-074)"
    )


BINARY_SCHEMA: JsonSchema = {
    "type": "object",
    "title": "Binary",
    "properties": {
        "type": {"type": "string", "enum": ["binary"]},
        "encoding": {"type": "string", "enum": ["base64"]},
        "value": {"type": "string", "contentEncoding": "base64"},
        "size_bytes": {"type": "integer", "minimum": 0},
        "content_type": {"type": "string"},
    },
    "required": ["type", "encoding", "value", "size_bytes"],
    "additionalProperties": False,
}
"""REQ-F-017: how ``bytes`` and ``treaty.Binary`` values are written"""


def _schema_for_base(base: object, scalars: ScalarRegistry, output: bool) -> JsonSchema:
    origin = typing.get_origin(base)
    if origin is typing.Literal:
        kind = "integer" if literal_kind(base) is int else "string"
        return {"type": kind, "enum": list(typing.get_args(base))}
    if origin is tuple and (args := typing.get_args(base)) and args[-1] is not Ellipsis:
        # A fixed-length tuple: one schema per position (draft-07 tuple validation)
        return {
            "type": "array",
            "items": [schema_for(a, scalars, output=output) for a in args],
            "additionalItems": False,
            "minItems": len(args),
            "maxItems": len(args),
        }
    if origin in (list, tuple):
        args = typing.get_args(base)
        item = args[0] if args else object
        return {"type": "array", "items": schema_for(item, scalars, output=output)}
    if origin is dict:
        key, value = typing.get_args(base)
        if key is not str:
            raise SchemaError(f"dict keys must be str: {base!r}")
        value = resolve_alias(value)
        if (
            is_union(value)
            and types.NoneType not in typing.get_args(value)
            and not (output and any(_object_type(v, scalars) for v in typing.get_args(value)))
        ):
            # dict[str, str | int]: a value of any of the scalars (#299)
            branches = [schema_for(v, scalars, output=output) for v in typing.get_args(value)]
            return {"type": "object", "additionalProperties": {"anyOf": branches}}
        return {"type": "object", "additionalProperties": schema_for(value, scalars, output=output)}
    if base is bytes or base is Binary:
        return dict(BINARY_SCHEMA)
    if isinstance(base, type):
        if base is bool:
            return {"type": "boolean"}
        if base is int:
            return {"type": "integer"}
        if base is float:
            return {"type": "number"}
        if base is str or base is Path:
            return {"type": "string"}
        if output and base in _TEMPORAL:
            # Before an app's own scalar of the class, as it always was, so no schema lock
            # of a date output drifts; unlike Decimal, whose output an app scalar replaces
            return {"type": "string", "format": _TEMPORAL[base]}
        if (spec := scalars.get(base)) is not None:
            # Before the built-ins it may replace, such as Decimal and an argument's date,
            # as serialization and parsing are
            scalar_schema = spec.json_schema()
            if base in _TEMPORAL:
                # No title naming the stdlib class, which no built-in date node has; nor a
                # format, as the app's text may not be RFC 3339 (#388)
                del scalar_schema["title"]
            return scalar_schema
        if base in _TEMPORAL:
            temporal: JsonSchema = {"type": "string", "format": _TEMPORAL[base]}
            if base not in _TEMPORAL_ARGUMENT:
                return temporal
            # An argument also carries the pattern its parser holds the text to
            return {**temporal, "pattern": _TEMPORAL_ARGUMENT[base]}
        if output and scalars.adapters.for_type(base) is not None:
            # An output adapter writes a class; reading one in is another registration
            return _lift_defs(scalars.adapters.schema(base), base)
        if base is Decimal:
            schema: JsonSchema = {"type": "string", "pattern": DECIMAL_PATTERN}
            # An argument says format: decimal; output keeps the schema locks recorded
            return schema if output else {**schema, "format": "decimal"}
        if issubclass(base, Enum):
            return _enum_schema(base)
        if dataclasses.is_dataclass(base):
            return _dataclass_schema(base, scalars, output)
    raise SchemaError(
        f"unsupported annotation {base!r}; register a class with app.scalar(...), or a "
        "model family with app.output_adapter(...)"
    )


# REQ-F-005: dates and times travel as ISO 8601 text, keyed by exact class
_TEMPORAL: dict[object, str] = {dt.datetime: "date-time", dt.date: "date", dt.time: "time"}
# Built-in date and datetime arguments: RFC 3339 text, a datetime with an offset
_TEMPORAL_ARGUMENT: dict[object, str] = {
    dt.date: f"^{DATE_TEXT}$",
    dt.datetime: f"^{DATETIME_TEXT}$",
}
# A Decimal is written and read as fixed-point text, so no float rounding touches it
DECIMAL_PATTERN = f"^{DECIMAL_TEXT}$"


def _temporal(value: dt.date | dt.time) -> str:
    """ISO 8601, with ``Z`` for UTC; a naive datetime names no instant, so it is refused"""
    if isinstance(value, dt.datetime) and value.utcoffset() is None:
        raise SchemaError(
            f"a naive datetime {value.isoformat()}; give it a tzinfo, such as datetime.UTC"
        )
    text = value.isoformat()
    return text.removesuffix("+00:00") + "Z" if text.endswith("+00:00") else text


def _decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise SchemaError(f"{value!r} is not a finite number, and JSON has no NaN or Infinity")
    return format(value, "f")


def _enum_schema(cls: type[Enum]) -> JsonSchema:
    """The JSON type of the members' values, which is what ``to_jsonable`` emits"""
    if issubclass(cls, Flag):
        # Members combine (READ | WRITE), so any non-negative integer can be emitted
        return {"type": "integer", "minimum": 0}
    values = [m.value for m in cls]
    if all(isinstance(v, str) for v in values):
        return {"type": "string", "enum": values}
    if all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return {"type": "integer", "enum": values}
    raise SchemaError(f"{cls.__qualname__}: enum values must be all strings or all integers")


_BUILDING: contextvars.ContextVar[frozenset[type]] = contextvars.ContextVar(
    "treaty_schema_building", default=frozenset()
)


class _Defs:
    """The ``$defs`` of one output schema being built: a key for each dataclass that holds
    itself, and the definitions an output adapter's schema brought"""

    def __init__(self, *, ordered: bool) -> None:
        self.ordered = ordered
        self.keys: dict[type, str] = {}
        self.schemas: dict[str, JsonSchema] = {}

    def key_for(self, cls: type) -> str:
        key = self.keys.get(cls)
        if key is None:
            # Two classes of one name, from two modules or two scopes, get two keys
            taken = {*self.keys.values(), *self.schemas}
            key = cls.__name__ if cls.__name__ not in taken else free_name(cls.__name__, taken)
            self.keys[cls] = key
        return key

    def adopt(self, schema: JsonSchema) -> JsonSchema:
        """``schema`` with its ``$defs`` moved here, renamed where a name is taken by a
        different definition"""
        defs = defs_of(schema)
        body = {k: v for k, v in schema.items() if k != DEFS_KEY}
        if not defs:
            return body
        renames: dict[str, str] = {}
        for name, definition in defs.items():
            taken = {*self.keys.values(), *self.schemas}
            if name in taken and self.schemas.get(name) != rename_refs(definition, renames):
                renames[name] = free_name(name, {*taken, *defs, *renames.values()})
        for name, definition in defs.items():
            self.schemas[renames.get(name, name)] = rename_refs(definition, renames)
        renamed: JsonSchema = rename_refs(body, renames)
        return renamed


_DEFS: contextvars.ContextVar[_Defs | None] = contextvars.ContextVar(
    "treaty_schema_defs", default=None
)


def _output_root(tp: object, scalars: ScalarRegistry, *, ordered: bool) -> JsonSchema:
    """An output schema, with ``$defs`` at its root when a type in it holds itself"""
    defs = _Defs(ordered=ordered)
    token = _DEFS.set(defs)
    try:
        schema = schema_for(tp, scalars, output=True)
        built: set[type] = set()
        while pending := [c for c in defs.keys if c not in built]:
            for cls in pending:
                # Each definition from the class alone, wherever it was first held
                outer = _BUILDING.set(frozenset({cls}))
                try:
                    definition = _dataclass_fields_schema(cls, scalars, True)
                finally:
                    _BUILDING.reset(outer)
                defs.schemas[defs.keys[cls]] = definition
                built.add(cls)
    finally:
        _DEFS.reset(token)
    return with_defs(schema, defs.schemas)


def _lift_defs(schema: JsonSchema, cls: type) -> JsonSchema:
    """An output adapter's schema, whose ``$defs`` a model that holds itself keeps, with
    them moved to the root of the output schema being built"""
    defs = _DEFS.get()
    if defs is None:
        if DEFS_KEY in schema:
            raise SchemaError(f"{cls.__qualname__}: $defs outside an output schema")
        return schema
    return defs.adopt(schema)


def _dataclass_schema(cls: type, scalars: ScalarRegistry, output: bool) -> JsonSchema:
    building = _BUILDING.get()
    if cls in building:
        defs = _DEFS.get()
        if not output or defs is None:
            raise SchemaError(
                f"{cls.__qualname__} refers to itself; a recursive argument type has no "
                "flag or JSON form to read"
            )
        return {"$ref": DEFS_PREFIX + defs.key_for(cls)}
    token = _BUILDING.set(building | {cls})
    try:
        return _dataclass_fields_schema(cls, scalars, output)
    finally:
        _BUILDING.reset(token)


def _dataclass_fields_schema(cls: type, scalars: ScalarRegistry, output: bool) -> JsonSchema:
    """Input: a field with a default may be left out. Output: every key is written, so
    each is required, but a ``volatile`` one, which ``--stable-output`` leaves out"""
    hints = type_hints(cls)
    properties: dict[str, JsonSchema] = {}
    required: list[str] = []
    for f in dataclasses.fields(cls):
        base, optional = strip_optional(hints[f.name])
        if output and optional and typing.get_origin(base) in (list, tuple, dict):
            _nullable_collection(f"{cls.__qualname__}.{f.name}", base)
        prop = schema_for(hints[f.name], scalars, output=output)
        spec = out_spec(f)
        if output and spec.ordered:
            prop = {**prop, "x-ordered": True}
        root = _DEFS.get()
        if output and spec.sort_key is not None and root is not None and root.ordered:
            # Only an ordered command's schema says so: there it tells the array this
            # field sorts from the ones the command keeps (#329)
            prop = {**prop, "x-sort-key": spec.sort_key}
        if output and spec.volatile:
            prop = {**prop, "x-volatile": True}
        if output and _masked(f.name, spec.high_entropy, prop):
            prop = {**prop, "x-high-entropy": True}  # REQ-F-058: a summary unless --unmask
        declared = f.metadata.get(FLAG_META)
        if not output and declared is not None:
            prop = {**prop, "description": declared.description}
            if declared.max_bytes is not None and "items" in prop:
                prop["items"] = {**prop["items"], "x-max-bytes": declared.max_bytes}
            elif declared.max_bytes is not None:
                prop["x-max-bytes"] = declared.max_bytes
        properties[f.name] = prop
        if output and not spec.volatile:
            required.append(f.name)
        elif not output and optional:
            continue  # an input's X | None may be left out, as the parser allows
        elif f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
            required.append(f.name)
    schema: JsonSchema = {
        "type": "object",
        "title": cls.__name__,
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _textual(prop: JsonSchema) -> bool:
    """A string, or an array of them, possibly nullable"""
    options = prop.get("anyOf")
    if isinstance(options, list):
        return any(isinstance(o, dict) and _textual(o) for o in options)
    kind = prop.get("type")
    kinds = kind if isinstance(kind, list) else [kind]
    if "string" in kinds:
        return True
    items = prop.get("items")
    return "array" in kinds and isinstance(items, dict) and _textual(items)


def _masked(name: str, declared: bool | None, prop: JsonSchema) -> bool:
    """Declared ``high_entropy=True``, or text under a credential's name"""
    if declared is not None:
        return declared
    return secret_field(name) and _textual(prop)


def _object_type(tp: object, scalars: ScalarRegistry) -> bool:
    """A dataclass, or a class an output adapter writes: what an output union holds"""
    tp = resolve_alias(tp)
    return is_dataclass_type(tp) or scalars.adapters.for_type(tp) is not None


def is_payload_type(tp: object, scalars: ScalarRegistry) -> bool:
    """True when values of this type serialize to a JSON object, array, or null"""
    base, _ = strip_optional(tp)
    if members := union_members(base):
        return all(is_payload_type(m, scalars) for m in members)
    if base is types.NoneType:
        return True
    if scalars.adapters.for_type(base) is not None:
        return True  # its schema is checked to be an object or array when it is built
    origin = typing.get_origin(base)
    return origin in (list, tuple, dict) or is_dataclass_type(base)


def binary_json(data: bytes, content_type: str | None = None) -> dict[str, object]:
    """REQ-F-017: bytes as a wrapper object whose ``value`` decodes back to them"""
    out: dict[str, object] = {
        "type": "binary",
        "encoding": "base64",
        "value": base64.b64encode(data).decode("ascii"),
        "size_bytes": len(data),
    }
    if content_type is not None:
        out["content_type"] = content_type
    return out


MAX_OUTPUT_DEPTH = 400
"""The most arrays and objects one value written as JSON nests: a tree deeper than this
is refused whole, before any of it is written, rather than failing part way through"""


def to_jsonable(
    value: object,
    scalars: ScalarRegistry,
    *,
    base: Path,
    context: bool = False,
    budget: NodeBudget | None = None,
) -> object:
    """Convert handler output into plain JSON types; fails on anything else. A relative
    ``Path`` is joined to ``base``, the run's working directory (REQ-F-040). A value that
    holds itself, or nests deeper than ``MAX_OUTPUT_DEPTH``, has no JSON form. The
    ``SchemaError`` raised carries in ``at`` the keys and indexes of the part that failed.
    With ``context``, an error's context: a value whose type can't be read, its
    ``__getattribute__`` raising, is written as ``[UNPRINTABLE]`` (#651). With a
    ``budget``, for an error's context, the items past it are ``CUT``, unconverted:
    containers shared many times over are not expanded without end (#598), yet a
    ``treaty.External`` among them is still refused, as converting it would be (#692).
    It counts what ``redacted`` counts on the result, and also the items past the depth
    limit, which ``redacted`` cuts uncounted (#584): a context within that limit that
    ``redacted`` writes in full is converted in full"""
    return _Jsonable(scalars, base, budget, context=context).value(value, 0)


def audit_jsonable(key: str, value: object, scalars: ScalarRegistry, *, base: Path) -> object:
    """``to_jsonable`` for an audit entry's argument named ``key``, on its way to ``scrub``,
    budgeted as ``scrub`` is (#613): containers shared many times over are not expanded
    without end. It counts by ``scrub``'s rule: a value under a secret-named key, the
    argument's own name or a key or field name inside it, is ``[REDACTED]``, neither
    converted nor counted, as ``scrub`` masks it unwalked; an item past ``scrub``'s depth
    limit is ``CUT``, unconverted and uncounted, as ``scrub`` cuts it; every other item
    counts one. So it counts no more than ``scrub`` does on the result, and a value
    ``scrub`` writes in full is converted in full"""
    if secret_name(key):
        return REDACTED
    return _Jsonable(scalars, base, NodeBudget(), context=False, masked=True).value(value, 0)


_PLAIN_KEY = re.compile(r"[^.\[\]\"\s]+")


def value_path(at: Sequence[str | int]) -> str | None:
    """``at`` spelled as the audit spells a field, with indexes: ``brackets[1].hi``,
    ``[2].hi`` at the top of a list; a key holding ``.``, a bracket, a quote, or a space,
    or an empty one, is quoted, ``["a.b"]``. None at the root. Keys and indexes only:
    a value never appears in it."""
    if not at:
        return None
    out: list[str] = []
    for part in at:
        if isinstance(part, int):
            out.append(f"[{part}]")
        elif _PLAIN_KEY.fullmatch(part):
            out.append(f".{part}" if out else part)
        else:
            out.append(f"[{json.dumps(part)}]")
    return "".join(out)


class _Jsonable:
    def __init__(
        self,
        scalars: ScalarRegistry,
        base: Path,
        budget: NodeBudget | None,
        *,
        context: bool,
        masked: bool = False,
    ) -> None:
        self.scalars = scalars
        self.base = base
        self.budget = budget
        self.context = context
        """Converting an error's context, where an unreadable value has a placeholder"""
        self.masked = masked
        """Whether a value under a secret-named key is ``[REDACTED]``, unconverted and
        uncounted, as ``scrub`` writes it (#613)"""
        self.open: set[int] = set()
        """The containers being converted, by id, from the root down to the current one"""
        self.checked: dict[int, object] = {}
        """The containers past the budget already checked for an External, by id; each
        kept, so its id isn't reused by a value made during the check. Shared by every
        cut item of the conversion, so together they check no more than ``MAX_NODES``"""

    def value(self, value: object, depth: int) -> object:
        # isinstance reads __class__ through the value's __getattribute__, user code (D-2)
        if self.context and not class_reads(value):
            return UNPRINTABLE
        scalars = self.scalars
        # A registered scalar first: a str or int subclass has its own serialize=
        if (spec := scalars.for_value(value)) is not None:
            return self.value(spec.serialize(value), depth)
        if (adapter := scalars.adapters.for_value(value)) is not None:
            return self.value(scalars.adapters.dump(value, adapter), depth)
        if isinstance(value, float) and not math.isfinite(value):
            raise SchemaError(f"{value!r} is not a finite number, and JSON has no NaN or Infinity")
        if isinstance(value, Enum):
            # Its value converted too, as a member of an Enum with a dataclass mixin holds
            # a dataclass there: one with no JSON form is refused here, never left for
            # json.dumps to raise once the envelope is written (#712). A member whose value
            # is the member itself is refused as a container that holds itself is
            if id(value) in self.open:
                raise SchemaError(
                    f"a {type(value).__name__} member whose value holds itself, which has "
                    "no JSON form"
                )
            self.open.add(id(value))
            try:
                return self.value(value.value, depth)
            finally:
                self.open.discard(id(value))
        if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 10_000:
            try:
                str(value)
            except ValueError:
                raise SchemaError("an integer too long to write as JSON") from None
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, Path):
            return str(value if value.is_absolute() else self.base / value)
        if isinstance(value, bytes):
            return binary_json(value)
        if isinstance(value, Binary):
            return binary_json(value.data, value.content_type)
        if isinstance(value, (dt.date, dt.time)):
            return _temporal(value)
        if isinstance(value, Decimal):
            return _decimal(value)
        if isinstance(value, External):
            raise _external()
        try:
            container = isinstance(value, (list, tuple, dict)) or (
                dataclasses.is_dataclass(value) and not isinstance(value, type)
            )
        except Exception:  # noqa: BLE001 - a metaclass's attribute lookup is user code
            # Its type can't be read, nor named: a placeholder in a context, as one whose
            # __class__ read raises is (#651); refused in data (#709)
            if self.context:
                return UNPRINTABLE
            raise SchemaError(
                "cannot serialize a value whose class's attribute lookup raises"
            ) from None
        if not container:
            raise SchemaError(
                f"cannot serialize {type(value).__name__} to JSON; register it with "
                "app.scalar(...), or its model family with app.output_adapter(...)"
            )
        if id(value) in self.open:
            raise SchemaError(
                f"a {type(value).__name__} that contains itself, which has no JSON form; "
                "return a tree whose children are new objects, or refer to a node by its id"
            )
        if depth >= MAX_OUTPUT_DEPTH:
            raise SchemaError(
                f"a value nested more than {MAX_OUTPUT_DEPTH} arrays and objects deep; "
                "return the tree flat, such as a list of {path, parent, depth} entries in "
                "depth-first order"
            )
        self.open.add(id(value))
        try:
            return self.container(value, depth + 1)
        finally:
            self.open.discard(id(value))

    def container(self, value: object, depth: int) -> object:
        # A try costs nothing until a SchemaError passes it; it gains its key on the way out,
        # so no path is built for a value that converts. An item past the budget is CUT
        # (in a context, once cut() found no External in it), the budget checked here
        # rather than in a helper: a frame per level more would reach the
        # recursion limit before MAX_OUTPUT_DEPTH. A masked key's value is REDACTED before
        # the budget is spent, as scrub masks it before it counts; with masking, an item
        # past scrub's depth limit is CUT, unconverted and uncounted, as scrub cuts it
        budget, masked = self.budget, self.masked
        deep = masked and depth > _MAX_DEPTH
        if isinstance(value, (list, tuple)):
            items: list[object] = []
            for i, v in enumerate(value):
                try:
                    items.append(
                        self.cut(v, depth)
                        if deep or (budget and budget.spent())
                        else self.value(v, depth)
                    )
                except SchemaError as exc:
                    exc.at = (i, *exc.at)
                    raise
            return items
        if isinstance(value, dict):
            out: dict[str, object] = {}
            for k, v in value.items():
                # In a context, a key whose __class__ read raises is no str either (#651)
                if (self.context and not class_reads(k)) or not isinstance(k, str):
                    raise SchemaError(f"dict keys must be str, got {type(k).__name__}")
                # read by both texts of a str subclass, as scrub reads a key (#694)
                if masked and not deep and secret_name(key_name(k)):
                    out[k] = REDACTED
                    continue
                try:
                    out[k] = (
                        self.cut(v, depth)
                        if deep or (budget and budget.spent())
                        else self.value(v, depth)
                    )
                except SchemaError as exc:
                    exc.at = (k, *exc.at)
                    raise
            return out
        assert dataclasses.is_dataclass(value) and not isinstance(value, type)
        fields: dict[str, object] = {}
        for f in dataclasses.fields(value):
            if deep:
                fields[f.name] = CUT
                continue
            if masked and secret_name(f.name):
                fields[f.name] = REDACTED
                continue
            try:
                item = getattr(value, f.name)
                fields[f.name] = (
                    self.cut(item, depth) if budget and budget.spent() else self.value(item, depth)
                )
            except SchemaError as exc:
                exc.at = (f.name, *exc.at)
                raise
        return fields

    def cut(self, value: object, depth: int) -> str:
        """``CUT`` for an item past the budget or the depth limit, unconverted, the item
        at ``depth`` as conversion would have met it. In an error's context it is checked
        first for a ``treaty.External``, which converting it would have refused (#692):
        each container once, by id, so the check costs the distinct containers, not the
        paths through shared ones (#598), and with a stack rather than recursion, so no
        depth reaches the recursion limit. A field read may make a fresh dataclass each
        time, so the check stops at ``MAX_OUTPUT_DEPTH``, as conversion would, and past
        ``MAX_NODES`` containers and Enum members checked in the whole conversion: past
        either nothing proves the rest holds no External, and it is refused as one. It
        runs no user code that conversion wouldn't: a value whose ``__class__`` read
        raises is skipped, as conversion writes it ``[UNPRINTABLE]`` (#651), and a
        registered scalar's or an adapter's value is never serialized or dumped, its own
        value not walked. The error's ``at`` is the cut item's place, not the External's
        inside it"""
        if not self.context:
            # An audit argument past scrub's limits is cut as scrub cuts it: an External
            # there reaches nobody, and one converted is written [UNPRINTABLE] anyway
            return CUT
        scalars, checked = self.scalars, self.checked
        stack = [(value, depth)]
        while stack:
            item, nested = stack.pop()
            # isinstance reads __class__ through the value's __getattribute__, user code
            if not class_reads(item):
                continue
            if scalars.for_value(item) is not None or scalars.adapters.for_value(item) is not None:
                continue
            if isinstance(item, External):
                raise _external()
            if isinstance(item, Enum):
                # Its value, as conversion converts it (#712); each member once, so one
                # whose value holds itself ends the check
                if id(item) not in checked:
                    _check_one_more(checked, item)
                    stack.append((item.value, nested))
                continue
            try:
                container = isinstance(item, (list, tuple, dict)) or (
                    dataclasses.is_dataclass(item) and not isinstance(item, type)
                )
            except Exception:  # noqa: BLE001 - a metaclass's attribute lookup is user code
                # Skipped, as conversion writes it [UNPRINTABLE] in a context (#709)
                continue
            if not container or id(item) in checked:
                continue
            if nested >= MAX_OUTPUT_DEPTH:
                raise SchemaError(
                    f"a part of error.context past its first {MAX_NODES} values nests more "
                    f"than {MAX_OUTPUT_DEPTH} arrays and objects deep, too deep to check for "
                    "a treaty.External; return a flatter context"
                )
            _check_one_more(checked, item)
            nested += 1
            if isinstance(item, dict):
                # items(), as conversion reads a dict, a subclass's own included
                stack.extend((v, nested) for _, v in item.items())
            elif isinstance(item, (list, tuple)):
                stack.extend((v, nested) for v in item)
            else:
                assert dataclasses.is_dataclass(item) and not isinstance(item, type)
                stack.extend((getattr(item, f.name), nested) for f in dataclasses.fields(item))
        return CUT


def _check_one_more(checked: dict[int, object], item: object) -> None:
    """Record ``item`` as checked for an External past the budget, kept so its id isn't
    reused; past ``MAX_NODES`` of them nothing proves the rest holds none (#692)"""
    if len(checked) >= MAX_NODES:
        raise SchemaError(
            f"a part of error.context past its first {MAX_NODES} values holds more than "
            f"{MAX_NODES} arrays, objects, and Enum members, too many to check for a "
            "treaty.External; return a smaller context"
        )
    checked[id(item)] = item


def _external() -> SchemaError:
    return SchemaError(
        "treaty.External, which marks a top-level value of error.context only; "
        "Out(external=True) or external=True marks data"
    )
