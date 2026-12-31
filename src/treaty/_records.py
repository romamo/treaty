"""Typed stdin records: ``stdin_records=Sec`` reads another command's output as ``Sec`` (#32).

Built on line mode (#33): each non-blank input line is one JSON object, either a bare record
(as ``--format ndjson`` and a stream's item lines write) or a treaty envelope (as
``--format json`` or ``jsonl`` writes; an exec line's stream events too). An envelope is
unwrapped here, so no consumer reimplements it, and so none can mistake a failed upstream
run for short valid input:

- ``ok: true`` yields its ``data``: an object is one record, an array one record per item,
  ``null`` none
- a stream's terminal envelope (``meta.end``), a whole response (no ``meta.seq``), or
  REQ-O-004's ``{"_summary": true, ...}`` line after bare records ends the input; nothing
  after it is read
- a numbered item line loses its ``_seq`` before it is built
- ``ok: false`` ends the run with ``UPSTREAM_FAILED``, the upstream error in ``context``
- stream events or numbered item lines that stop before their terminal line (the producer
  was killed) end the run with ``UPSTREAM_INCOMPLETE``, rather than look like the end of
  the input
- a heartbeat line is skipped

Each record is checked as an exec line's argument values are, field by field against the
dataclass's annotations, then built, so its ``__post_init__`` runs. A line that fails ends
the run with ``RECORD_INVALID``, its 1-based number and the field in ``context``; the
values of its secret-named fields are ``[REDACTED]`` there (#544), as they are in a
``treaty.Exit`` its ``__post_init__`` raises, whose code and exit status stay (#547).
Every other failure here exits 1: the handler has started (REQ-F-002).

A batch command (one returning ``Batch[T]``) reads its records ahead instead, before the
handler runs (``Records.read_ahead``), so it acts on none when one is malformed: each
malformed record is a ``ParseError``, exit 2 (REQ-C-037, REQ-C-006).
"""

from __future__ import annotations

import dataclasses
import functools
import json
import typing
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

from ._adapters import OutputAdapters
from ._envelope import class_reads
from ._errors import CliExit, ParseError, RegistrationError, SchemaError, UserCodeError, user_code
from ._flags import apply_scalar, inferred_secret
from ._lines import Lines
from ._parse import check_json_base
from ._protect import SOURCE_KEY, TRUSTED_KEY, protect
from ._redact import (
    MIN_REDACTED,
    LearnedSecrets,
    line_fragments,
    redacted,
    replacer,
    scrub,
    scrub_fields,
)
from ._scalars import ScalarRegistry
from ._schema import JsonSchema, schema_for, secret_leaves
from ._types import Classified, FlagType, classify, type_hints
from ._values import ExitCodeName, InvalidValue

RECORD_INVALID = "RECORD_INVALID"
UPSTREAM_FAILED = "UPSTREAM_FAILED"
UPSTREAM_INCOMPLETE = "UPSTREAM_INCOMPLETE"
UPSTREAM_TRUNCATED = "UPSTREAM_TRUNCATED"
"""A warning: an upstream envelope said its ``data`` was cut or was one page of more"""

ENVELOPE_KEYS = frozenset({"ok", "data", "error", "meta", "warnings"})
_HEARTBEAT_KEYS = frozenset({"status", "heartbeat", "elapsed_ms"})
_HEARTBEAT_STEP = "step"
"""A heartbeat inside ``ctx.step`` names the step in progress (REQ-C-008)"""
SUMMARY_KEY = "_summary"
"""``"_summary": true`` marks REQ-O-004's terminal line of a stream of bare items"""
SEQ_KEY = "_seq"
"""A numbered stream's item line position, from 1: framework metadata, never a field"""
COUNT_KEY = "_count"
"""A numbered stream's item lines, on its summary line"""
ITEMS_EMITTED_KEY = "items_emitted"
"""``meta`` of a numbered stream's error envelope: the last ``_seq`` it wrote"""
_TRUST_KEYS = frozenset({SOURCE_KEY, TRUSTED_KEY})
"""Trust tags an external upstream adds (REQ-F-035); not fields of the record"""
_GENERAL = ExitCodeName("GENERAL_ERROR")
_NO_SCALARS = ScalarRegistry()
"""No registered scalar: a secret's value walked as plain values, none of its user code run"""

WarnSink = Callable[[str, str, Mapping[str, object]], None]


@dataclass(frozen=True, slots=True)
class RecordField:
    name: str
    target: Classified
    required: bool

    @property
    def secret(self) -> bool:
        """Named for a secret, as an argument field is inferred one"""
        return inferred_secret(self.name, self.target)


@dataclass(frozen=True, slots=True)
class RecordSpec:
    """The record type of a ``stdin_records=`` command, read once at registration"""

    cls: type
    fields: tuple[RecordField, ...]
    schema: JsonSchema
    scalars: ScalarRegistry = dataclasses.field(compare=False, repr=False)
    """The app's registered scalars and output adapters, which serialize a value in a
    record ``Exit``'s data before it is redacted (#711)"""

    @classmethod
    def inspect(cls, record: object, scalars: ScalarRegistry, where: str) -> RecordSpec:
        """A frozen dataclass whose fields take what an argument field takes: scalars,
        enums, Literals, registered scalars, ``X | None``, and arrays of scalars"""
        if not isinstance(record, type) or not dataclasses.is_dataclass(record):
            raise RegistrationError(
                f"{where}: stdin_records takes a frozen dataclass, not {record!r}"
            )
        if not record.__dataclass_params__.frozen:  # type: ignore[attr-defined]
            raise RegistrationError(
                f"{where}: stdin_records={record.__qualname__} must be frozen: records are values"
            )
        hints = type_hints(record)
        fields: list[RecordField] = []
        for f in dataclasses.fields(record):
            if not f.init:
                continue
            try:
                target = classify(hints[f.name], scalars)
            except SchemaError as exc:
                raise RegistrationError(
                    f"{where}: stdin_records {record.__qualname__}.{f.name}: {exc}"
                ) from None
            defaulted = (
                f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING
            )
            fields.append(RecordField(f.name, target, not defaulted and not target.optional))
        return cls(record, tuple(fields), schema_for(record, scalars), scalars)

    def has(self, name: str) -> bool:
        """Whether the record type has a field of that name"""
        return any(f.name == name for f in self.fields)

    def build(self, value: object, line: int, learned: LearnedSecrets) -> object:
        """One record from a JSON value, or ``RECORD_INVALID`` naming the line and field,
        its secret-named fields' values written as ``[REDACTED]`` (#544), as they are in a
        ``treaty.Exit`` its ``__post_init__`` raises (#547). Every record, built or failed,
        adds their spellings to ``learned``, which the run redacts from ``HANDLER_CRASHED``
        (#549) and from what reaches stderr, such as the handler logging the error it
        caught, an ``Exit``'s cause (#557), or a built record's secret field (#565)"""
        if not isinstance(value, dict):
            raise _invalid(line, None, f"line {line} is a JSON {_kind(value)}, not an object")
        values: dict[str, object] = {}
        try:
            record = self._build(value, values, line, learned)
        except CliExit as exc:
            # RECORD_INVALID, or a treaty.Exit its __post_init__ raised, whose code and exit
            # status stay the author's (#547)
            spellings = self._secret_spellings(value, values)
            learned.update(spellings)
            self._scrub(exc, spellings)
            raise
        # The handler may log a built record's secret field, as it may a secret argument's
        learned.update(self._secret_spellings(value, values))
        return record

    def _secret_spellings(self, raw: dict[str, object], built: dict[str, object]) -> set[str]:
        """Every spelling of the record's secret-named fields' values, as the input gave
        them and as they were built (a scalar's ``parse=`` result), each line of a
        multi-line one too"""
        spellings: set[str] = set()
        for f in self.fields:
            if f.secret:
                for given in (raw, built):
                    if f.name in given:
                        spellings |= _spellings(given[f.name], self.scalars)
        return spellings | line_fragments(spellings, MIN_REDACTED)

    def _scrub(self, exc: CliExit, spellings: set[str]) -> None:
        """Replace in ``exc``'s message, detail, suggestion, fix command, fix required,
        conflict id and data every one of ``spellings``, the record's secret-named fields'
        values (#547, #552). Its context has only the values under secret-named keys
        masked here: the run serializes it before it redacts ``spellings``, which it holds
        too, as for any ``Exit``, so a set is refused whatever it holds (#597)"""
        if not spellings:
            return
        redact = replacer(spellings)
        exc.message = redact(exc.message)
        exc.args = (exc.message,)  # str(exc), as a traceback writes it
        if isinstance(exc.detail, str):
            exc.detail = redact(exc.detail)
        if exc.suggestion is not None:
            exc.suggestion = redact(exc.suggestion)
        if isinstance(exc.fix_command, str):
            # Still the same command, its secret argument written [REDACTED]
            exc.fix_command = redact(exc.fix_command)
        if isinstance(exc.fix_required, str):
            exc.fix_required = redact(exc.fix_required)
        if isinstance(exc.conflict_id, str):
            exc.conflict_id = redact(exc.conflict_id)
        # Redacted, a set holding a secret would become a list the strict serializer lets
        # through, where a clean one is refused with INVALID_EXIT
        exc.context = scrub_fields(exc.context)
        # Redacted here, as a handler that catches the Exit may return it in a success
        # envelope the run does not redact. A set stays a set, so the strict serializer
        # refuses it whatever it holds, or a registered scalar takes it (#641), and a cycle
        # stays one, which it refuses too (#631); a namedtuple stays one, another tuple
        # subclass with a secret becomes a list (#568), and a dataclass with a secret is
        # rebuilt as one of its type, its fields redacted (#689). A registered scalar's or
        # an output adapter's value is serialized through it, then redacted, as the error
        # path redacts it once serialized (#560, #711). Data is no error context: written
        # whole, never cut at json_safe's depth (#584)
        exc.data = redacted(exc.data, redact, cut=False, sets=True, serial=self._serialized)

    def _serialized(self, value: object) -> object:
        """``value`` one step on to JSON, through its registered scalar's ``serialize=`` or
        its output adapter's ``dump``, as the run writes it; ``value`` itself when it has
        neither, or when that user code raises, so the run's own serialization answers it
        as it would one holding no secret (#711)"""
        # isinstance reads __class__ through the value's __getattribute__, user code (#651)
        if not class_reads(value):
            return value
        scalars = self.scalars
        if (spec := scalars.for_value(value)) is not None:
            call = functools.partial(spec.serialize, value)
        elif (adapter := scalars.adapters.for_value(value)) is not None:
            call = functools.partial(scalars.adapters.dump, value, adapter)
        else:
            return value
        try:
            return user_code(call)
        except UserCodeError:
            return value

    def _build(
        self,
        value: dict[str, object],
        values: dict[str, object],
        line: int,
        learned: LearnedSecrets,
    ) -> object:
        """The record, each field's built value kept in ``values`` as it is built"""
        known = {f.name: f for f in self.fields}
        for key, raw in value.items():
            if key in _TRUST_KEYS:
                continue
            spec = known.get(key)
            if spec is None:
                raise _invalid(
                    line,
                    key,
                    f"line {line} has {key!r}, which {self.cls.__qualname__} has no field for",
                    suggestion="drop the key, or have the producer keep only these fields "
                    f"with --fields {','.join(known)}",
                )
            values[key] = _value(spec, raw, line)
        missing = [f.name for f in self.fields if f.required and f.name not in values]
        if missing:
            raise _invalid(line, missing[0], f"line {line} lacks {', '.join(missing)}")
        for f in self.fields:
            if f.name not in values and f.target.optional and not _has_default(self.cls, f.name):
                values[f.name] = None
        try:
            return self.cls(**values)
        except ParseError as exc:
            raise _invalid(line, exc.field, f"line {line}: {exc.message}") from None
        except InvalidValue as exc:
            raise _invalid(line, None, f"line {line}: {exc}") from None
        except CliExit:
            raise
        except BaseException:  # noqa: BLE001 - __post_init__ is user code; re-raised as it is
            # A bug, answered HANDLER_CRASHED, whose message may quote a secret field; a
            # sys.exit() there too, which is no Exception (#557)
            learned.update(self._secret_spellings(value, values))
            raise


def _has_default(cls: type, name: str) -> bool:
    f = next(f for f in dataclasses.fields(cls) if f.name == name)
    return f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING


def _value(spec: RecordField, raw: object, line: int) -> object:
    target = spec.target
    if raw is None:
        if target.optional:
            return None
        raise _invalid(line, spec.name, f"line {line}: {spec.name!r} is null")
    secret = spec.secret
    try:
        if target.flag_type is FlagType.ARRAY:
            item = target.item
            if not isinstance(raw, list) or item is None:
                raise ParseError(f"{spec.name!r} expects an array")
            items = [_scalar(item, v, spec.name, secret) for v in raw]
            return list(items) if typing.get_origin(target.base) is list else tuple(items)
        return _scalar(target, raw, spec.name, secret)
    except ParseError as exc:
        raise _invalid(line, spec.name, f"line {line}: {exc.message}") from None


def _scalar(target: Classified, raw: object, name: str, secret: bool) -> object:
    base = check_json_base(target, raw, name)
    if target.scalar is None:
        return base
    # A secret's parser may quote the value in its message, so its message is left out
    return apply_scalar(target.scalar, base, name, secret=secret)


def _spellings(value: object, scalars: ScalarRegistry) -> set[str]:
    """Every spelling of a secret field's value a message may quote, at least
    ``MIN_REDACTED`` long: its ``str`` and ``repr``, the escaped forms ``repr`` and JSON put
    in a message, and those of each item of an array or mapping, one secret each. A boolean
    or null has none, an item's too, nor an array of only those: a mistyped ``true`` is no
    secret, and its ``True`` would blank every later ``True`` the run writes (#569). A value
    too large to spell whole, or holding a cycle, is spelled by its leaves instead, each
    shared container walked once, as a secret argument is (#766)"""
    if value is None:
        return set()
    texts: list[str] = []
    leaves: list[str] = []
    small = True
    if not isinstance(value, (str, int, float)):
        try:
            leaves, small = user_code(functools.partial(secret_leaves, value, scalars))
        except UserCodeError:
            # A registered scalar's serialize= or an adapter's dump raised on a value the
            # handler may never write: walk it as plain values instead, not crash the run
            leaves, small = secret_leaves(value, _NO_SCALARS)
    if small:
        values = [value]
        if isinstance(value, dict):
            values += value.values()
        elif isinstance(value, (list, tuple)):
            values += value
        for one in values:
            if not _no_secret(one):
                texts += (str(one), repr(one))
    else:
        texts = leaves
    spellings: set[str] = set()
    for form in texts:
        if len(form) >= MIN_REDACTED:
            spellings |= {form, repr(form)[1:-1], json.dumps(form)[1:-1]}
    return spellings


def _no_secret(value: object) -> bool:
    """Whether ``value`` is a boolean, a null, or an array of only those at any depth, such
    as ``[[true]]``: no secret, whose spelling would blank that text in the whole run. The
    check comes before any number handling, as ``bool`` is an ``int``. It walks the array
    without recursion, as ``json.loads`` takes one nested past the recursion limit, and each
    array once, as a scalar's ``parse=`` may build one that holds itself"""
    pending = [value]
    seen: set[int] = set()
    while pending:
        one = pending.pop()
        if isinstance(one, (list, tuple)):
            if id(one) not in seen:
                seen.add(id(one))
                pending += one
        elif one is not None and not isinstance(one, bool):
            return False
    return True


def _kind(value: object) -> str:
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, bool):
        return "boolean"
    return "null" if value is None else "number"


def _invalid(
    line: int, field: str | None, message: str, *, suggestion: str | None = None
) -> CliExit:
    context: dict[str, object] = {"line": line}
    if field is not None:
        context["field"] = field
    return CliExit(
        _GENERAL,
        message,
        code=RECORD_INVALID,
        context=context,
        suggestion=suggestion or "fix the producer, or pass only its records that match",
    )


def _refused(exc: CliExit) -> ParseError:
    """A malformed record read ahead of the handler: phase 1, so ``ARG_ERROR``, exit 2"""
    return ParseError(exc.message, context=exc.context, suggestion=exc.suggestion)


class Records(Iterator[object]):
    """``ctx.stdin_records``: each record of the input, built as the handler iterates"""

    def __init__(
        self, lines: Lines, spec: RecordSpec, warn: WarnSink, learned: LearnedSecrets
    ) -> None:
        self._lines = lines
        self._spec = spec
        self._warn = warn
        self._learned = learned
        """Spellings of the secret fields of each record read, built or failed, which the
        run redacts from ``HANDLER_CRASHED`` (#549) and stderr (#557, #565)"""
        self._queue: deque[tuple[int, object]] = deque()
        self._ended = False
        self._events = 0
        """Stream events read, whose terminal envelope must follow"""
        self._built: deque[object] | None = None
        """Every record, built by ``read_ahead`` before the handler runs"""

    def __iter__(self) -> Records:
        return self

    def __next__(self) -> object:
        if self._built is not None:
            if not self._built:
                raise StopIteration
            return self._built.popleft()
        line, value = self._next_value()
        return self._spec.build(value, line, self._learned)

    def read_ahead(self) -> None:
        """Read and build every record now, before the handler runs, which then iterates
        them as before. Every malformed record joins one ``ParseError``; any other failure
        of the input (``UPSTREAM_FAILED``, ``LINE_TOO_LARGE``, ...) raises its ``CliExit``,
        and a record's ``__post_init__`` or a scalar's ``parse=`` that crashes raises
        ``UserCodeError``"""
        built: deque[object] = deque()
        refused: list[ParseError] = []
        while True:
            try:
                line, value = self._next_value()
            except StopIteration:
                break
            except CliExit as exc:
                if exc.code != RECORD_INVALID:
                    raise
                refused.append(_refused(exc))  # a line that is not JSON; the next may be
                continue
            try:
                built.append(
                    user_code(functools.partial(self._spec.build, value, line, self._learned))
                )
            except UserCodeError as exc:
                cause = exc.cause
                if not isinstance(cause, CliExit):
                    raise
                if cause.code != RECORD_INVALID:
                    # treaty.Exit from a __post_init__: the record's own, redacted by build
                    raise cause from None
                refused.append(_refused(cause))
        if refused:
            raise ParseError.combine(refused)
        self._built = built

    def _next_value(self) -> tuple[int, object]:
        """The next record's line and JSON value, not built yet"""
        while not self._queue:
            if self._ended:
                raise StopIteration
            self._read()
        return self._queue.popleft()

    def _read(self) -> None:
        """Queue the records of the next line, or end the input"""
        try:
            text = next(self._lines)
        except StopIteration:
            self._ended = True
            if self._events:
                raise CliExit(
                    _GENERAL,
                    f"the input stopped after {self._events} stream events without its "
                    "terminal envelope: the producer did not finish",
                    code=UPSTREAM_INCOMPLETE,
                    context={"line": self._lines.number, "events": self._events},
                    suggestion="rerun the producer; its last records may be missing",
                ) from None
            raise
        line = self._lines.number
        if not text.strip():
            return
        from ._json5 import loads_strict

        try:
            # As exec reads a plan line: a Decimal field keeps the number as written
            value = loads_strict(text)
        except ValueError as exc:
            raise _invalid(line, None, f"line {line} is not JSON: {exc}") from None
        if not isinstance(value, dict) or not _is_envelope(value):
            if isinstance(value, dict) and _is_heartbeat(value):
                return
            if isinstance(value, dict) and value.get(SUMMARY_KEY) is True:
                # REQ-O-004's terminal line after bare items: never a record
                self._ended = True
                self._lines.close()
                return
            if isinstance(value, dict) and SEQ_KEY in value and not self._spec.has(SEQ_KEY):
                # A numbered stream's item line: _seq is the stream's, not the record's,
                # and the stream owes its terminal line (REQ-O-004). A record type with a
                # _seq field of its own is never numbered, so there it is the field
                value = {k: v for k, v in value.items() if k != SEQ_KEY}
                self._events += 1
            self._queue.append((line, value))
            return
        self._envelope(value, line)

    def _envelope(self, envelope: dict[str, object], line: int) -> None:
        meta = envelope["meta"]
        assert isinstance(meta, dict)  # _is_envelope
        if envelope["ok"] is not True:
            self._ended = True
            self._lines.close()
            raise _upstream_failed(envelope, meta, line)
        self._truncated(envelope, meta, line)
        data = envelope["data"]
        items = data if isinstance(data, list) else [] if data is None else [data]
        self._queue.extend((line, item) for item in items)
        if meta.get("end") is True or "seq" not in meta:
            self._ended = True  # a stream's last line, or a whole response
            self._lines.close()
        else:
            self._events += 1

    def _truncated(self, envelope: dict[str, object], meta: dict[str, object], line: int) -> None:
        pagination = meta.get("pagination")
        more = isinstance(pagination, dict) and pagination.get("has_more") is True
        warnings = envelope["warnings"]
        cut = isinstance(warnings, list) and any(
            isinstance(w, dict) and w.get("code") == "FIELD_TRUNCATED" for w in warnings
        )
        if more or cut:
            why = "is one page of more" if more else "had fields cut to fit its output cap"
            self._warn(
                UPSTREAM_TRUNCATED,
                f"the upstream response on line {line} {why}; the records read are not all",
                {"line": line, "has_more": more, "field_truncated": cut},
            )


def _is_envelope(value: dict[str, object]) -> bool:
    return (
        value.keys() == ENVELOPE_KEYS
        and isinstance(value["ok"], bool)
        and isinstance(value["meta"], dict)
    )


def _is_heartbeat(value: dict[str, object]) -> bool:
    keys = value.keys() - {_HEARTBEAT_STEP}
    return keys == _HEARTBEAT_KEYS and value["heartbeat"] is True


def _upstream_failed(envelope: dict[str, object], meta: dict[str, object], line: int) -> CliExit:
    """``UPSTREAM_FAILED`` with the upstream error, secret-named keys redacted and
    high-entropy values masked, as they would be in this command's own ``data``"""
    error = envelope["error"]
    # An undeclared object: no output adapter can apply to it
    upstream = protect(scrub("", error), object, unmask=False, adapters=OutputAdapters()).data
    code = error.get("code") if isinstance(error, dict) else None
    exit_code = meta.get("exit_code")
    context: dict[str, object] = {"line": line, "upstream": upstream}
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        context["upstream_exit_code"] = exit_code
    command = meta.get("command")
    if isinstance(command, str):
        context["upstream_command"] = command
    return CliExit(
        _GENERAL,
        f"the upstream command failed with {code if isinstance(code, str) else 'an error'}",
        code=UPSTREAM_FAILED,
        context=context,
        suggestion="fix the upstream failure in context.upstream, then rerun the pipeline",
    )
