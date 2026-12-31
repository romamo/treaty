"""What a secret name is, and the redaction the log layers apply (REQ-F-034).

One vocabulary: an input field inferred secret, a setting ``--show-config`` hides, a
``ctx.log`` field, and an error context key printed on stderr all match ``SECRET_NAME``.
Output ``data`` is not redacted (REQ-F-034 is log-layer only); ``_protect`` masks it,
using the narrower ``secret_field`` so ``author`` and ``token_count`` stay readable.
"""

from __future__ import annotations

import dataclasses
import functools
import re
import sys
import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import cast

from ._envelope import (
    _MAX_DEPTH,
    CUT,
    UNPRINTABLE,
    NodeBudget,
    Shown,
    printed,
    strip_7bit_escapes,
    strip_escapes,
)

REDACTED = "[REDACTED]"
MIN_REDACTED = 4
"""Shorter values would redact every digit or letter they share with a message"""
OMITTED = "[OMITTED]"
"""A field declared ``audit=False``, as the audit log writes it"""

# REQ-F-034's six substrings plus cookie and a pass segment: API_KEY, *_TOKEN, DB_PASS,
# Authorization, Cookie, X-Api-Key, AUTH_URL, ...
SECRET_NAME = re.compile(
    r"token|secret|password|key|credential|auth|cookie|(^|[_-])pass($|[_-])", re.IGNORECASE
)

# The last word of an output field that holds a credential by its name
_SECRET_WORDS = frozenset(
    {
        "token",
        "secret",
        "password",
        "passwd",
        "passphrase",
        "pass",
        "credential",
        "credentials",
        "cookie",
        "auth",
        "authorization",
        "apikey",
    }
)
_PUBLIC_WORDS = frozenset({"public", "pub"})
_WORD = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def secret_name(name: str) -> bool:
    """A name whose value is written as ``[REDACTED]`` in logs and diagnostics"""
    return SECRET_NAME.search(name) is not None


def secret_field(name: str) -> bool:
    """An output field whose name says it holds a credential: its last word is one, as in
    ``access_token``, ``client_secret``, or ``api_key`` (``key`` counts after another word,
    unless that word is ``public`` or ``pub``). ``token_count``, ``author``, ``public_key``,
    and a bare ``key`` of a key/value listing do not."""
    words = _words(name)
    if not words:
        return False
    if words[-1] == "key":
        return len(words) > 1 and not public_key_name(name)
    return words[-1] in _SECRET_WORDS


def public_key_name(name: str) -> bool:
    """A field named for a public key, which is meant to be shared: ``public_key``,
    ``publicKey``, ``ssh-pub-key``. Only the word right before ``key`` counts, so
    ``pub_sub_key`` and ``public_repo_deploy_key`` stay credential names."""
    words = _words(name)
    return len(words) > 1 and words[-1] == "key" and words[-2] in _PUBLIC_WORDS


def _words(name: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(name)]


# Context fields treaty's own errors fill with names, never values: a profile's differing
# keys, the variables a token can come from, and the setting a bad value was given for.
# Their names match SECRET_NAME, but masking them on stderr hides the fix, not a secret
NAME_CONTEXT = frozenset(
    {
        ("CONFLICT", "changed_keys"),
        ("TOKEN_REQUIRED", "token_env_vars"),
        ("CONFIG_INVALID", "key"),
    }
)


CYCLE = "[CYCLE]"
"""A container met again inside itself, where a walk cuts the cycle (#580). Past
``json_safe``'s depth limit (#584) or a walk's node budget (#598), a walk writes ``CUT``
in place of the rest: a value is never read deeper than the envelope shows it"""


def _entered(value: object, path: frozenset[int]) -> frozenset[int] | None:
    """``path``, the ids of the containers from the root down, with ``value`` added; None
    when ``value`` is already on it, a cycle. One object reached by two paths is no cycle.
    No id is on it twice, so its size is the depth of what it leads to"""
    if id(value) in path:
        return None
    return path | {id(value)}


def redacted(
    value: object,
    redact: Callable[[str], str],
    *,
    cut: bool = True,
    sets: bool = False,
    serial: Callable[[object], object] | None = None,
) -> object:
    """A JSON value with the run's secret values replaced: in every string, and a number
    equal to a numeric secret (#258), mapping keys included (#262). A container that holds
    itself becomes ``[CYCLE]`` where it comes back (#580). What lies deeper than
    ``json_safe``'s limit becomes ``...`` (#584), and so does the rest past ``MAX_NODES``
    values, never a value left unredacted (#598), unless ``cut`` is off: a command's
    ``data``, which ``json_safe`` never cuts, is written whole, and walked down to
    ``MAX_OUTPUT_DEPTH``, below which treaty writes nothing (#691). With ``sets``, for a
    value not yet serialized: a set holding a secret stays a set of its type where it can,
    so the strict serializer refuses it, or a registered scalar takes it, as it would a
    clean one (#641); a container met again inside itself is left as it is there, so the
    serializer refuses the cycle (#631); and a dataclass's fields are redacted too, the
    dataclass rebuilt as one of its type, so it serializes as it would have with only its
    leaves changed (#689). With ``serial``, which gives a value one step on to JSON, or
    the value itself when it has no such step, such as a registered scalar's ``serialize=``
    result: a value it steps on is redacted as that form, and kept as it is when nothing
    in that form is taken out, so it serializes as it would have (#711)"""
    return _redacted(value, redact, frozenset(), cut, sets, _budget(cut), serial)


def _budget(cut: bool) -> NodeBudget:
    """A new walk's node budget. With ``cut`` off, for a command's data (the
    ``exec_fallback`` result, the entries ``audit-log`` reads back), one no walk spends:
    data is never cut, only an error's context and the diagnostics beside it"""
    return NodeBudget() if cut else NodeBudget.unbounded()


def _redacted(
    value: object,
    redact: Callable[[str], str],
    path: frozenset[int],
    cut: bool,
    sets: bool,
    budget: NodeBudget,
    serial: Callable[[object], object] | None,
) -> object:
    # one id per container above, so the path's size is the depth
    if (cut and len(path) > _MAX_DEPTH) or budget.spent():
        return CUT
    # Before a str: a str subclass may be a registered scalar with its own serialize=
    if serial is not None and (form := serial(value)) is not value:
        # At the value's own depth, as the serializer converts the form
        new = _redacted(form, redact, path, cut, sets, budget, serial)
        return value if _kept(new, form) else new
    if isinstance(value, Shown):
        # Both texts redacted, so the stderr line still has the masked one (#745)
        text, logged = redact(value), redact(value.logged)
        return value if _kept(text, value) and _kept(logged, value.logged) else Shown(text, logged)
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, PurePath):
        return _path(value, redact, sets)
    if not isinstance(value, _CONTAINERS):
        dataclass = sets and _is_dataclass(value)
        if dataclass is None:
            return REDACTED
        if not dataclass:
            return _number(value, redact)
    # Checked before a dataclass is entered too, so a chain of them is walked no deeper
    # than treaty writes (#691)
    if not cut and len(path) >= _output_depth():
        return _unwritten(value)
    if not isinstance(value, _CONTAINERS):
        within = _entered(value, path)
        if within is None:
            return value
        fields = _fields(value)
        if fields is None:
            return REDACTED
        # Walked here, not in a helper: a frame per level more than the serializer takes
        # would reach the recursion limit on a chain it writes
        return _dataclass(
            value,
            fields,
            [_redacted(v, redact, within, cut, sets, budget, serial) for v in fields.values()],
        )
    inner = _entered(value, path)
    if inner is None:
        return value if sets else CYCLE
    if isinstance(value, dict):
        # A list, not a generator: one frame per level, so a value as deep as treaty
        # writes is walked under the recursion limit
        entries = [
            (k, _redacted(v, redact, inner, cut, sets, budget, serial)) for k, v in value.items()
        ]
        return _keyed(entries, redact)
    if isinstance(value, list):
        return [_redacted(v, redact, inner, cut, sets, budget, serial) for v in value]
    if isinstance(value, (set, frozenset)):
        items = list(value)
        new = [_redacted(v, redact, inner, cut, sets, budget, serial) for v in items]
        kept = _kept_set(value, new) if sets and not _kept(new, items) else None
        return _set(value, items, new) if kept is None else kept
    old = _items(value)
    if old is None:
        return REDACTED
    if _field_names(value):  # rebuilt by _make in storage order, as _scrub reads it (#602)
        old = list(tuple.__iter__(value))
    return _tuple(value, old, [_redacted(v, redact, inner, cut, sets, budget, serial) for v in old])


_CONTAINERS = (dict, list, tuple, set, frozenset)


def _is_dataclass(value: object) -> bool | None:
    """A dataclass instance, told by its type as the strict serializer tells it. None when
    the lookup raises: it runs the type's metaclass, user code, so the type can't be told
    and the whole value is written as ``[REDACTED]``, as a dataclass whose field read
    raises is, and the run goes on (#709)"""
    try:
        return dataclasses.is_dataclass(type(value))
    except Exception:  # noqa: BLE001 - a metaclass's attribute lookup is user code
        return None


def _fields(value: object) -> dict[str, object] | None:
    """A dataclass's fields by name, each read once. None when a read raises: its field
    reads are user code, and its fields can't be told, so the whole value is written as
    ``[REDACTED]``, as a tuple subclass whose ``__iter__`` raises is (#578), and the run
    goes on"""
    try:
        names = [f.name for f in dataclasses.fields(value)]  # type: ignore[arg-type]
        return {name: getattr(value, name) for name in names}
    except Exception:  # noqa: BLE001 - a dataclass's attribute reads are user code
        return None


def _dataclass(value: object, fields: dict[str, object], new: list[object]) -> object:
    """A dataclass whose ``fields`` were redacted as ``new`` (#689): left as it is with
    nothing to hide, so a scalar's ``serialize=`` still gets it, else one of its type
    holding the redacted fields, made without running its ``__init__`` or
    ``__post_init__``, frozen or slotted as it is. When a field's own descriptor, or its
    class's layout, refuses them, the whole value is written as ``[REDACTED]``"""
    names, old = list(fields), list(fields.values())
    if all(map(_kept, new, old, strict=True)):
        return value
    try:
        rebuilt = object.__new__(type(value))
        for name, item in zip(names, new, strict=True):
            object.__setattr__(rebuilt, name, item)
    except Exception:  # noqa: BLE001 - a field's descriptor, and its class's layout, are user code
        return REDACTED
    return rebuilt


def _set(value: set[object] | frozenset[object], old: list[object], items: list[object]) -> object:
    """A set with its items redacted (#573): left as it is with nothing to hide, so a
    scalar's ``serialize=`` still gets it, else a list of the redacted items sorted by
    their text, since two may now be equal and a set has no order of its own; an item
    whose ``__str__`` raises sorts as ``[UNPRINTABLE]`` (#585)"""
    if _kept(items, old):
        return value
    return sorted(items, key=printed)


def _kept_set(value: set[object] | frozenset[object], items: list[object]) -> object:
    """A set of ``value``'s type holding the redacted ``items``, built by ``set``'s and
    ``frozenset``'s own constructors, so a subclass's are not run; None when a redacted item
    is unhashable, such as a tuple subclass become a list, or an item's own ``__hash__`` or
    ``__eq__`` raises"""
    try:
        if isinstance(value, frozenset):
            return frozenset.__new__(type(value), items)
        kept = set.__new__(type(value))
        set.update(kept, items)
    except Exception:  # noqa: BLE001 - an item's __hash__ and __eq__ are user code
        return None
    return kept


def _items(value: tuple[object, ...]) -> list[object] | None:
    """A tuple's items, read once. None for a subclass whose own ``__iter__`` raises: its
    items can't be told, so the whole value is written as ``[REDACTED]``, never its text,
    and the error being reported is still written (#578)"""
    if type(value) is tuple:
        return list(value)
    try:
        return list(value)
    except Exception:  # noqa: BLE001 - a tuple subclass's __iter__ is user code
        return None


def _tuple(value: tuple[object, ...], old: list[object], items: list[object]) -> object:
    """A tuple whose items ``old`` were redacted as ``items``. A plain tuple stays one
    (#562). A subclass with nothing to hide is left as it is, so a scalar's
    ``serialize=`` still gets it; else a
    namedtuple is rebuilt with ``_make``, and any other subclass, whose constructor may
    take other arguments, becomes a list (#568), as does a namedtuple whose ``_make`` of
    its own refuses the redacted items, or whose metaclass refuses the lookup of
    ``_make`` or ``_fields``: the error being reported is still written"""
    if type(value) is tuple:
        return tuple(items)
    if _kept(items, old):
        return value
    cls = type(value)
    try:
        make = getattr(cls, "_make", None)
        if callable(make) and hasattr(cls, "_fields"):
            return make(items)
    except Exception:  # noqa: BLE001 - _make, and a metaclass's attribute lookup, are user code
        return items
    return items


def _kept(new: object, old: object) -> bool:
    """Whether redacting ``old`` gave ``new`` with nothing taken out, told without an
    item's own ``__eq__``, which may say it equals anything or raise. What redaction leaves
    as it is comes back as the same object, a string or container as an equal copy. The
    walk follows ``new``, whose cycles are cut, so a cyclic ``old`` ends it too (#580)"""
    if new is old:
        return True
    if isinstance(old, str):
        return type(new) is str and str.__eq__(new, old) is True
    if isinstance(old, list) or type(old) is tuple:
        kind = list if isinstance(old, list) else tuple
        return type(new) is kind and len(new) == len(old) and all(map(_kept, new, old, strict=True))
    if isinstance(old, dict):
        return (
            type(new) is dict
            and len(new) == len(old)
            and all(
                _kept(nk, ok) and _kept(nv, ov)
                for (nk, nv), (ok, ov) in zip(new.items(), old.items(), strict=True)
            )
        )
    return False


def _number(value: object, redact: Callable[[str], str]) -> object:
    """``[REDACTED]`` for a number whose decimal spelling holds a secret spelling, as an
    ``int`` secret flag's is once it is at least the minimum length; any other value as it
    is. Equal numbers match: 987654.0 is the secret 987654. So does a number the secret's
    text is part of, as it is in a string: -987654 and 9876540 hand out the secret 987654.
    A bool is no number here: ``True`` is not the secret 1"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if isinstance(value, int) and _unspellable(value):
        # str() refuses it, and no secret flag holds one that long: written as the
        # envelope writes it (#626)
        return _described(value)
    spellings = {str(value)}
    if isinstance(value, float) and value.is_integer():
        spellings.add(str(int(value)))
    elif isinstance(value, int) and abs(value) <= _EXACT_FLOAT:
        spellings.add(str(float(value)))
    if any(redact(spelling) != spelling for spelling in spellings):
        return REDACTED
    return value


def _path(value: PurePath, redact: Callable[[str], str], sets: bool) -> object:
    """A path redacted by its text, as a string is (#725), read as the serializer writes
    it: an absolute ``Path`` by its ``str``, a relative one by the text it is joined to the
    working directory with, which no ``__str__`` of a subclass changes. Left as it is with
    nothing to hide, so it serializes as before; else the redacted text, which, with
    ``sets``, for a value not yet serialized, is a relative ``Path`` still, so the serializer
    joins it to the working directory, and a path the serializer refuses, one that is no
    ``Path``, a ``PurePath`` of its flavour still. A subclass whose text can't be read, its
    ``__str__`` or ``is_absolute`` raising, is written as ``[REDACTED]``"""
    try:
        concrete = isinstance(value, Path)
        relative = concrete and not value.is_absolute()
        text = str(Path(value)) if relative else str(value)
    except Exception:  # noqa: BLE001 - a path subclass's __str__ and is_absolute are user code
        return REDACTED
    hidden = redact(text)
    # Told by str's own comparison: a __str__ may return a str subclass that says it
    # equals anything
    if _kept(hidden, text):
        return value
    if sets and relative:
        return Path(hidden)
    if sets and not concrete:
        # Its own flavour, so it is refused under the name a clean one is
        return (PureWindowsPath if isinstance(value, PureWindowsPath) else PurePosixPath)(hidden)
    return hidden


_EXACT_FLOAT = 2**53
"""The largest integer every float spells exactly"""


def _unspellable(value: int) -> bool:
    """An int past the interpreter's digit limit, which ``str()`` refuses (0 is no limit).
    Read, never raised: treaty sets no process-wide limit (D-21)"""
    limit = sys.get_int_max_str_digits()
    return limit > 0 and value.bit_length() > limit * 3 and abs(value) >= 10**limit


def _described(value: int) -> str:
    """A huge int as the envelope's context writes it"""
    from ._parse import describe_number  # _parse imports this module through _flags

    return describe_number(value)


def key_name(key: object) -> str:
    """A mapping key as the text a secret name is read from: its ``str``, or, for a ``str``
    subclass whose own ``__str__`` returns other text, the text ``json.dumps`` writes for
    it when only that one names a secret (#694). So the key is a secret name when either
    text is one, and no ``__str__`` of the author's unmasks it"""
    if isinstance(key, int) and not isinstance(key, bool) and _unspellable(key):
        return _described(key)
    text = printed(key)
    # type(), not isinstance: that reads __class__, user code that may raise (#651)
    if issubclass(type(key), str) and not secret_name(text):
        written = str.__str__(cast(str, key))
        if secret_name(written):
            return written
    return text


def _keyed(
    items: Iterable[tuple[object, object]], redact: Callable[[str], str]
) -> dict[object, object]:
    """A mapping's entries with their keys redacted as values are (#262): a secret used as
    a key is no less handed out. Two keys that redact to the same text both stay, the
    later one as ``[REDACTED]#2``, ``#3``, and so on, never one overwriting the other. A
    key of another type, such as a tuple, is read by its ``str``, the text it is printed
    as once made JSON, and replaced by that text redacted if it holds a secret, or by
    ``[UNPRINTABLE]`` when its ``__str__`` raises (#585)"""
    shown: dict[object, object] = {}
    for key, value in items:
        if isinstance(key, str):
            new: object = redact(key)
        elif isinstance(key, (int, float)):
            new = _number(key, redact)
        else:
            text = printed(key)
            # one whose __str__ raises is its placeholder, so a second one is suffixed
            new = key if text != UNPRINTABLE and redact(text) == text else redact(text)
        if new in shown:
            n = 2
            while f"{new}#{n}" in shown:
                n += 1
            new = f"{new}#{n}"
        shown[new] = value
    return shown


def _unchanged(text: str) -> str:
    return text


def scrub(
    key: str,
    value: object,
    redact: Callable[[str], str] = _unchanged,
    *,
    cut: bool = True,
    texts: bool = False,
) -> object:
    """A JSON value on its way to a log or stderr: ``[REDACTED]`` under a secret name at
    any depth, and ``redact`` applied to every other string and number. The single entry point the
    audit log (REQ-O-030) must call. A container that holds itself becomes ``[CYCLE]``
    where it comes back (#580). What lies deeper than ``json_safe``'s limit becomes ``...``
    (#584), and so does the rest past ``MAX_NODES`` values (#598), unless ``cut`` is off: a
    command's ``data`` is written whole, and walked down to ``MAX_OUTPUT_DEPTH``, below
    which treaty writes nothing (#690). With ``texts``, for a value ``json_safe`` will write
    as its text, as a stderr line writes an error's or a warning's context: a dataclass
    whose fields hide something is its text with them masked (``dataclass_text``, #745)"""
    return _scrub(key, value, redact, frozenset(), cut, _budget(cut), texts)


def _scrub(
    key: str,
    value: object,
    redact: Callable[[str], str],
    path: frozenset[int],
    cut: bool,
    budget: NodeBudget,
    texts: bool = False,
) -> object:
    if cut and len(path) > _MAX_DEPTH:  # one id per container above, so its size is the depth
        return CUT
    if secret_name(key):
        return REDACTED
    if budget.spent():
        return CUT
    if isinstance(value, str):
        # A dataclass json_safe already wrote as its text, the masked text it carries
        return redact(value.logged if texts and isinstance(value, Shown) else value)
    if isinstance(value, PurePath):
        return _path(value, redact, sets=False)
    if not isinstance(value, _CONTAINERS):
        if texts and not isinstance(value, (int, float)):
            dataclass = _is_dataclass(value)
            if dataclass is None:
                return REDACTED
            if dataclass:
                return _dataclass_text(value, redact, path, cut, budget)
        return _number(value, redact)
    if not cut and len(path) >= _output_depth():
        return _unwritten(value)
    inner = _entered(value, path)
    if inner is None:
        return CYCLE
    if isinstance(value, dict):
        # Built here, not by _scrub_fields: one frame per level, so a value as deep as
        # treaty writes is walked under the recursion limit
        entries = [
            (k, _scrub(key_name(k), v, redact, inner, cut, budget, texts)) for k, v in value.items()
        ]
        return _keyed(entries, redact)
    if isinstance(value, list):
        return [_scrub("", v, redact, inner, cut, budget, texts) for v in value]
    if isinstance(value, (set, frozenset)):
        items = list(value)
        new = [_scrub("", v, redact, inner, cut, budget, texts) for v in items]
        return _set(value, items, new)
    # its shape stays, as redacted's does (#562, #568); a namedtuple's items are read under
    # their field names, as a mapping's values are under their keys (#574)
    old = _items(value)
    if old is None:
        return REDACTED
    names = _field_names(value)
    if names:  # named in storage order, whatever order its own __iter__ yields (#602)
        old = list(tuple.__iter__(value))
    return _tuple(
        value,
        old,
        [
            _scrub(names[i] if i < len(names) else "", v, redact, inner, cut, budget, texts)
            for i, v in enumerate(old)
        ],
    )


class _Text(str):
    """A dataclass's masked text inside a value ``repr`` writes, written by ``repr`` as
    it is, unquoted, as the dataclass's own ``repr`` was"""

    __slots__ = ()

    def __repr__(self) -> str:
        return str.__str__(self)


def logged_text(value: object, path: frozenset[int], budget: NodeBudget) -> str | None:
    """The text a log layer writes for ``value``, an object ``json_safe`` writes as its
    text, when it differs from that text: a dataclass with its credential-named fields
    masked at any depth (``_dataclass_text``), or ``[REDACTED]`` when whether it is one
    can't be told. None for anything else, and for a dataclass with nothing to hide.
    Walked from ``json_safe``'s ``path`` within its ``budget``"""
    dataclass = _is_dataclass(value)
    if dataclass is None:
        return REDACTED
    if not dataclass:
        return None
    text = _dataclass_text(value, _unchanged, path, True, budget)
    return None if text is value else cast(str, text)


def _dataclass_text(
    value: object,
    redact: Callable[[str], str],
    path: frozenset[int],
    cut: bool,
    budget: NodeBudget,
) -> object:
    """A dataclass on a log layer that writes it as its text (#745): left as it is when
    none of its fields, at any depth, is masked or redacted, so it prints as before; else,
    when its text is the ``repr`` dataclasses generates, that ``repr`` with each field
    written as it was scrubbed, ``password='[REDACTED]'``, so the line keeps its shape; a
    dataclass whose ``__repr__`` or ``__str__`` is its own is ``[REDACTED]`` whole, since
    its text can't be masked by field, as is one whose fields can't be read. Met again
    inside itself, it is ``...``, as its generated ``repr`` writes it"""
    within = _entered(value, path)
    if within is None:
        return _Text("...")
    fields = _fields(value)
    if fields is None:
        return REDACTED
    # Each in this walk, under its own name: a deeper dataclass is masked as part of it
    new = {
        name: _scrub(name, item, redact, within, cut, budget, texts=True)
        for name, item in fields.items()
    }
    if all(_kept(new[name], item) for name, item in fields.items()):
        return value
    shown = _generated_repr(type(value))
    if shown is None:
        return REDACTED  # its own __repr__ or __str__ may write any field
    qualname, names = shown
    if not set(names) <= new.keys():
        return REDACTED  # a field its repr writes is no field of the instance's own type
    if all(_kept(new[name], fields[name]) for name in names):
        return value  # only a field its repr leaves out was masked
    try:
        parts = [f"{name}={new[name]!r}" for name in names]
    except Exception:  # noqa: BLE001 - a field value's __repr__ is user code
        return UNPRINTABLE
    return _Text(f"{qualname}({', '.join(parts)})")


def _generated_repr(cls: type) -> tuple[str, list[str]] | None:
    """The name and the fields ``str`` of an instance of a dataclass ``cls`` writes, when
    its text is the ``repr`` dataclasses generates: ``__str__`` is ``object``'s, and the
    ``__repr__`` it finds is the one ``@dataclass`` wrote, which ``reprlib.recursive_repr``
    wraps around the code it compiles; None when either is the class's own, or its
    metaclass's lookups raise"""
    try:
        if _owner(cls, "__str__") is not object:
            return None
        owner = _owner(cls, "__repr__")
        code = getattr(getattr(vars(owner)["__repr__"], "__wrapped__", None), "__code__", None)
        if code is None or code.co_filename != "<string>" or code.co_name != "__repr__":
            return None
        if not dataclasses.is_dataclass(owner):
            return None
        return cls.__qualname__, [f.name for f in dataclasses.fields(owner) if f.repr]
    except Exception:  # noqa: BLE001 - a metaclass's attribute lookups are user code
        return None


def _owner(cls: type, name: str) -> type:
    """The class of ``cls``'s method resolution order that defines ``name``; every class
    has ``object`` last, which defines ``__str__`` and ``__repr__``"""
    return next(owner for owner in cls.__mro__ if name in vars(owner))


def _field_names(value: tuple[object, ...]) -> tuple[str, ...]:
    """A namedtuple's field names, one for each item; none for a plain tuple, any other
    subclass, or one whose ``_fields`` is no tuple of names as long as it is. Looking up
    ``_fields`` on the class may run its metaclass's code: an error from it names none"""
    if type(value) is tuple:
        return ()
    try:
        fields = getattr(type(value), "_fields", None)
    except Exception:  # noqa: BLE001 - a metaclass's attribute lookup is user code
        return ()
    if (
        type(fields) is tuple
        and len(fields) == tuple.__len__(value)
        and all(type(name) is str for name in fields)
    ):
        return cast(tuple[str, ...], fields)
    return ()


def scrub_fields(
    fields: Mapping[str, object] | Mapping[object, object],
    redact: Callable[[str], str] = _unchanged,
    *,
    cut: bool = True,
) -> dict[str, object]:
    """Each field scrubbed under its own name, the names redacted too (#262): a log
    record's fields, an error's context, an audit entry's arguments. Past ``json_safe``'s
    limit, a field at depth 1, the rest is ``...``, and so is the rest past ``MAX_NODES``
    values (#598), unless ``cut`` is off: fields ``json_safe`` already cut from their own
    roots, each within its own budget, are not cut again (#584)"""
    return _scrub_fields(fields, redact, frozenset({id(fields)}), cut, _budget(cut))


def _scrub_fields(
    fields: Mapping[str, object] | Mapping[object, object],
    redact: Callable[[str], str],
    path: frozenset[int],
    cut: bool,
    budget: NodeBudget,
) -> dict[str, object]:
    entries = [(k, _scrub(key_name(k), v, redact, path, cut, budget)) for k, v in fields.items()]
    return cast(dict[str, object], _keyed(entries, redact))


@functools.cache
def _output_depth() -> int:
    """``MAX_OUTPUT_DEPTH``, read once the walk first needs it"""
    from ._schema import MAX_OUTPUT_DEPTH  # _schema imports this module

    return MAX_OUTPUT_DEPTH


def _unwritten(value: object) -> object:
    """A container nested ``MAX_OUTPUT_DEPTH`` deep in a walk that never cuts (#690):
    treaty writes nothing that deep, and refuses a value holding one whole, so a plain
    list, dict, or tuple is left as it is, unwalked. Any other, which a registered scalar
    or output adapter might still write, is ``[REDACTED]``: never a secret written"""
    return value if type(value) in (list, dict, tuple) else REDACTED


class StreamRedactor:
    """One streamed pipe's text, redacted as it arrives in pieces (``ctx.run(stream=True)``)
    of ``fixed``, the run's own secrets, and of ``learned``, the run's growing set, read
    as it is at each piece: matched against its index, never copied or compiled, so a
    stream costs no more however many secrets the run has learned (#576). While nothing is
    learned, ``fixed`` alone are matched, by one regex, as ``growing_replacer`` does.

    A line longer than the stream's split arrives as several pieces, and a secret can be
    cut between two. Of a piece that does not end its line, the last ``longest - 1``
    characters are held back and read with the next piece, ``longest`` as it is then, a
    secret another thread learned since the stream started included. So a secret that
    starts in what is let through always ends in it too, and is replaced whole"""

    def __init__(self, fixed: Collection[str], learned: LearnedSecrets | None = None) -> None:
        ordered = sorted(set(fixed), key=len, reverse=True)
        self._pattern = re.compile("|".join(map(re.escape, ordered))) if ordered else None
        self._learned = learned
        self._indexes = (_Index(ordered),) if learned is None else (_Index(ordered), learned.index)
        self._held = ""

    def feed(self, text: str, *, ended: bool) -> str | None:
        """The redacted text to echo now: all of it once ``ended``, else what can be let
        through, or ``None`` while it is all held"""
        buffer = self._held + text
        hold = max(max(index.longest for index in self._indexes) - 1, 0)
        cut = len(buffer) if ended else max(len(buffer) - hold, 0)
        if self._learned is not None and self._learned.index:
            let_through, cut = _redacted_until(buffer, self._indexes, cut)
        else:
            let_through, cut = self._matched(buffer, cut)
        self._held = buffer[cut:]
        return let_through if ended or let_through else None

    def _matched(self, buffer: str, cut: int) -> tuple[str, int]:
        """``buffer`` up to ``cut`` with each fixed secret replaced, and where it ended: a
        match begun before ``cut`` is let through whole"""
        parts: list[str] = []
        start = 0
        if self._pattern is not None:
            for match in self._pattern.finditer(buffer):
                if match.start() >= cut:
                    break
                parts += (buffer[start : match.start()], REDACTED)
                start = match.end()
                cut = max(cut, start)
        parts.append(buffer[start:cut])
        return "".join(parts), cut

    def flush(self) -> str | None:
        """What is still held when the pipe closes, redacted"""
        return self.feed("", ended=True) if self._held else None


def replacer(spellings: Collection[str]) -> Callable[[str], str]:
    """Replace every one of ``spellings`` with ``REDACTED``, the longest first. A secret a
    terminal escape splits, such as ``hun\\x1b[0mter2``, is whole once ``clean`` takes the
    escape out, and a terminal shows it whole as it is: where the text without its escapes
    holds one, the text goes without them (#277). Both cleanings the text may get later are
    looked at, ``clean``'s of the 7-bit escapes alone and ``strip_escapes``'s of the C1
    forms too: an unended ``\\x9d`` takes the rest of the text in the one, and not in the
    other. Each step takes at least one escape out, so the loop ends"""
    ordered = sorted(spellings, key=len, reverse=True)

    def replaced(text: str) -> str:
        for spelling in ordered:
            text = text.replace(spelling, REDACTED)
        return text

    return _through_escapes(replaced)


def _through_escapes(replaced: Callable[[str], str]) -> Callable[[str], str]:
    """``replaced``, applied to the text and, while it holds terminal escapes, to the text
    without them too (``replacer``)"""

    def redact(text: str) -> str:
        text = replaced(text)
        while "\x1b" in text or "\x9b" in text or "\x9d" in text:
            for bare in (strip_7bit_escapes(text), strip_escapes(text)):
                hidden = replaced(bare)
                if hidden != bare:
                    text = hidden
                    break
            else:
                return text
        return text

    return redact


class _Bucket:
    """The spellings of one ``_Index`` that start with the same ``MIN_REDACTED``
    characters, by length, the longest length first"""

    __slots__ = ("by_length", "lengths")

    def __init__(self) -> None:
        self.by_length: dict[int, set[str]] = {}
        self.lengths: tuple[int, ...] = ()


class _Index:
    """Spellings, each at least ``MIN_REDACTED`` long, found in a text in one pass whose
    work per character stays the same however many are indexed: the text's next
    ``MIN_REDACTED`` characters pick a bucket, then one set lookup per length in it.

    ``add`` is the caller's to serialize; reading needs no lock: a length is in
    ``by_length`` before ``lengths`` names it, a bucket is whole before it is filed, and
    ``longest`` counts a spelling before it can be found"""

    def __init__(self, spellings: Iterable[str] = ()) -> None:
        self._buckets: dict[str, _Bucket] = {}
        self.longest = 0
        """The length of the longest spelling indexed, 0 while there is none"""
        for spelling in spellings:
            self.add(spelling)

    def add(self, spelling: str) -> None:
        if len(spelling) < MIN_REDACTED:
            raise ValueError(f"a redacted spelling is at least {MIN_REDACTED} characters long")
        self.longest = max(self.longest, len(spelling))
        key = spelling[:MIN_REDACTED]
        bucket = self._buckets.get(key)
        fresh = bucket is None
        if bucket is None:
            bucket = _Bucket()
        size = len(spelling)
        same = bucket.by_length.get(size)
        if same is None:
            bucket.by_length[size] = {spelling}
            bucket.lengths = tuple(sorted((*bucket.lengths, size), reverse=True))
        else:
            same.add(spelling)
        if fresh:
            self._buckets[key] = bucket

    def __bool__(self) -> bool:
        return bool(self._buckets)

    def longest_at(self, text: str, at: int, longer_than: int) -> int:
        """The length of the longest spelling at ``at`` in ``text`` longer than
        ``longer_than``, else ``longer_than``"""
        bucket = self._buckets.get(text[at : at + MIN_REDACTED])
        if bucket is not None:
            for size in bucket.lengths:
                if size <= longer_than:
                    break
                if text[at : at + size] in bucket.by_length[size]:
                    return size
        return longer_than


def _replace_indexed(text: str, indexes: tuple[_Index, ...]) -> str:
    """Each spelling of ``indexes`` in ``text`` replaced with ``REDACTED``. Spellings that
    overlap, such as a shorter one starting left of a longer one, are replaced as one, so
    none of either is left behind; ones that only touch are replaced one by one"""
    return _redacted_until(text, indexes, len(text))[0]


def _redacted_until(text: str, indexes: tuple[_Index, ...], cut: int) -> tuple[str, int]:
    """``text`` up to ``cut`` with each spelling of ``indexes`` replaced, as
    ``_replace_indexed`` replaces them, and where it ended. A spelling begun before
    ``cut`` is replaced whole, past it too. A run of overlapping spellings that reaches
    past ``cut`` ends it where the run starts instead: a spelling overlapping its end may
    not have arrived yet (``StreamRedactor``)"""
    parts: list[str] = []
    start = 0
    span: tuple[int, int] | None = None
    for at in range(len(text) - MIN_REDACTED + 1):
        if span is not None and at >= span[1]:
            if span[1] > cut:
                break
            parts += (text[start : span[0]], REDACTED)
            start = span[1]
            span = None
        if span is None and at >= cut:
            break
        longest = 0
        for index in indexes:
            longest = index.longest_at(text, at, longest)
        if longest:
            span = (at, at + longest) if span is None else (span[0], max(span[1], at + longest))
    if span is not None and span[1] > cut:
        cut = span[0]
    elif span is not None:
        parts += (text[start : span[0]], REDACTED)
        start = span[1]
    parts.append(text[start:cut])
    return "".join(parts), cut


class LearnedSecrets:
    """Secret spellings a run learns as it goes, such as those of each ``stdin_records=``
    record's secret-named fields (#557, #565), kept for the run. Added to from any thread.

    Indexed as they are added, so a redaction made before one was learned replaces it
    from then on, and its work per write does not grow with how many are known: a run of
    thousands of records, each with its own token, logs a line per record in linear time"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._known: set[str] = set()
        self.index = _Index()

    def update(self, spellings: Iterable[str]) -> None:
        with self._lock:
            for spelling in spellings:
                if spelling not in self._known:
                    self.index.add(spelling)
                    self._known.add(spelling)

    def __len__(self) -> int:
        return len(self._known)

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            return iter(frozenset(self._known))


def growing_replacer(fixed: Collection[str], learned: LearnedSecrets) -> Callable[[str], str]:
    """``replacer`` of ``fixed`` and of ``learned``, which the run adds to as it goes, on
    another thread too: a spelling learned after this was made is replaced from then on.
    While ``learned`` is empty, ``replacer``'s alone; then one pass over both indexes,
    never a rebuild over everything learned so far (#565)"""
    alone = replacer(fixed)
    both: Callable[[str], str] | None = None

    def redact(text: str) -> str:
        nonlocal both
        if not learned.index:
            return alone(text)
        if both is None:
            indexes = (_Index(fixed), learned.index)
            both = _through_escapes(functools.partial(_replace_indexed, indexes=indexes))
        return both(text)

    return redact


def line_fragments(spellings: Collection[str], shortest: int) -> set[str]:
    """Each line of a multi-line secret, at least ``shortest`` long: a streamed child's
    output, printed text, and what reaches descriptor 1 go to stderr line by line, where
    the whole value never appears in one line. Its indentation is no part of the length: a
    line of only spaces would replace every run of them in every message"""
    return {
        line
        for spelling in spellings
        if "\n" in spelling
        for line in spelling.splitlines()
        if len(line.strip()) >= shortest
    }


# The text a library logs, prints, or raises. ``crumb`` is Yahoo's request token, and the others
# are whole words ``secret_field`` cannot split
_TEXT_SECRET_WORDS = frozenset({"crumb", "csrf", "csrftoken", "jwt", "sessionid"})
_WHOLE_LINE = frozenset({"authorization", "proxy-authorization", "cookie", "cookies", "set-cookie"})
"""Names whose bare value has spaces in it, so it goes to the end of its line"""
# Possessive, and begun only where a name begins, so a long run of letters is read once
_NAMED = re.compile(
    r"""(?<![\w-])(?P<name>[\w-]++)
    (?:(?P<quote>\\*+['"])[ \t]*+(?:[:,]|=(?!=))|[ \t]*+(?::(?!//)|=(?!=)))[ \t]*+""",
    re.VERBOSE,
)
_OPENING = re.compile(r"""[bB]?(\\*+)(['"])""")
_BARE = re.compile(r"""[^\s&,;()\[\]{}<>"'\\]++""")
_NO_VALUE = frozenset({"none", "null", "true", "false"})
_LINE_END = re.compile(r"[\r\n]|\Z")
_JAR = re.compile(r"(<Cookie [^=\s<>]*+=)[^\s<>]++")
# Up to the authority's last ``@``, as urllib3 and ``urllib.parse`` split it
_USERINFO = re.compile(r"(://[^/\s:@]*+:)[^/?#\s]+(?=@)")
_BEARER = re.compile(r"\b(bearer[ \t]++)(?=[^\s\d]*+\d)[\w.~+/=-]{8,}+", re.IGNORECASE)


def mask_credentials(text: str) -> str:
    """``text`` with ``[REDACTED]`` for each value written under a credential's name, such
    as ``crumb = '...'``, ``Cookie: ...``, ``"api_key": "..."``, or ``?token=...``, and for
    a bearer token, a cookie jar's values, and a password in a URL (REQ-F-051). For what a
    library logs, prints, or raises: its secrets were never declared, so only the text
    tells them. A value written without its name, as in ``got abc123``, is not found"""
    parts: list[str] = []
    done = 0
    line_end = -1
    for match in _NAMED.finditer(text):
        if match.start() < done or not _text_secret(match["name"]):
            continue
        if match.end() > line_end:  # looked up once a line, not once a name
            found = _LINE_END.search(text, match.end())
            line_end = len(text) if found is None else found.start()
        start, end = _value(text, match, line_end)
        if start == end or text[start:end].lower() in _NO_VALUE:
            continue
        parts += (text[done:start], REDACTED)
        done = end
    parts.append(text[done:])
    shown = "".join(parts)
    for pattern in (_JAR, _USERINFO, _BEARER):
        shown = pattern.sub(rf"\1{REDACTED}", shown)
    return shown


def _text_secret(name: str) -> bool:
    words = _words(name)
    return (
        secret_field(name)
        or name.lower() in _WHOLE_LINE
        or (bool(words) and words[-1] in _TEXT_SECRET_WORDS)
    )


def _value(text: str, name: re.Match[str], line_end: int) -> tuple[int, int]:
    """Where the value after ``name`` starts and ends, its quotes left out"""
    at = name.end()
    opening = _OPENING.match(text, at)
    if opening is not None:
        return opening.end(), _closing(text, opening, line_end)
    if name["name"].lower() in _WHOLE_LINE:
        return at, line_end
    # What follows a mask is the rest of a value a long line's cut split
    masked = at + len(REDACTED) if text.startswith(REDACTED, at) else at
    bare = _BARE.match(text, masked)
    return at, at if bare is None else bare.end()


def masking(redact: Callable[[str], str]) -> Callable[[str], str]:
    """``redact``, the declared secrets whole, then ``mask_credentials``"""
    return lambda text: mask_credentials(redact(text))


def _closing(text: str, opening: re.Match[str], limit: int) -> int:
    """The end of a quoted value: the next quote behind as many backslashes as the opening
    one has, or ``limit``, the end of the line, when none closes it"""
    depth = len(opening[1])
    at = text.find(opening[2], opening.end(), limit)
    while at != -1:
        slashes = at
        while slashes > opening.end() and text[slashes - 1] == "\\":
            slashes -= 1
        if at - slashes <= depth:
            return slashes if depth else at
        at = text.find(opening[2], at + 1, limit)
    return limit
