"""The response envelope written on every exit in JSON mode."""

from __future__ import annotations

import dataclasses
import json
import math
import operator
import re
import sys
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from typing import IO
from urllib.parse import urlsplit, urlunsplit

from ._errors import RegistrationError
from ._exit import RetryStrategy

# Deeper than this, echoed input is cut: an agent needs the shape, not 1,000 brackets
_MAX_DEPTH = 32
MAX_NODES = 10_000
"""The values one walk of an error context visits before it writes the rest as ``CUT``,
each container counted as one value as each item in it is. Containers shared many times
over hold no cycle, yet a chain ``x1 = [x0, x0]``, ..., ``x31 = [x30, x30]`` reaches
``x0`` 2**32 times (#598)"""
CUT = "..."
"""What a walk writes past its depth limit or its node budget"""


@dataclass(slots=True)
class NodeBudget:
    """One walk's count of the values it may still visit; a new one for each walk, so
    two walks on two threads never share it"""

    left: int = MAX_NODES

    @classmethod
    def unbounded(cls) -> NodeBudget:
        """A budget no walk spends: a command's data is never cut, only an error's
        context and the diagnostics beside it"""
        return cls(sys.maxsize)

    def spent(self) -> bool:
        """Take one value from the budget: True once there was none left to take"""
        self.left -= 1
        return self.left < 0


UNPRINTABLE = "[UNPRINTABLE]"
"""What an object whose ``__str__`` raises is written as (#585)"""


def printed(value: object) -> str:
    """``value``'s text, or ``[UNPRINTABLE]`` when its ``__str__`` raises: never part of
    its text, nor its ``repr``"""
    try:
        return str(value)
    except Exception:  # noqa: BLE001 - an object's __str__ is user code
        return UNPRINTABLE


def class_reads(value: object) -> bool:
    """Reading ``value.__class__`` raises nothing. ``isinstance`` reads it when the type
    doesn't match, through the object's ``__getattribute__``; an object whose read raises
    is written as ``[UNPRINTABLE]`` (#642)"""
    try:
        value.__class__  # noqa: B018 - the read is the check
    except Exception:  # noqa: BLE001 - an object's __getattribute__ is user code
        return False
    return True


def json_safe(value: object, *, keep_keys: bool = False) -> object:
    """Error context is diagnostic and holds whatever a parser or handler put there:
    rejected input (NaN, an int too long for ``str()``, deep nesting) or objects such
    as a Decimal or Path. Everything becomes JSON; unknown objects become their text,
    ``[UNPRINTABLE]`` when their ``__str__`` raises. A mapping key whose text an earlier
    key took, such as ``"1"`` after ``1`` or a second ``[UNPRINTABLE]``, is suffixed
    ``#2``, ``#3``, and so on, as the redaction walk's are (#589).
    A container met again inside itself becomes ``[CYCLE]`` there (#583), and past
    ``MAX_NODES`` values the rest is ``...`` (#598). With ``keep_keys``, a mapping key
    json.dumps spells itself (``True``, ``None``, ``1.5``) stays as it is, so a terminal
    still prints it as JSON spells it (#606)"""
    # Imported here, not at the top: _redact imports this module, so a top-level import
    # would be circular. The cycle marker and the path step are #581's, not a second copy
    from ._redact import CYCLE, _entered

    budget = NodeBudget()

    def key(k: object) -> object:
        if not class_reads(k):
            return UNPRINTABLE
        # An int key too long for str() is spelled as such a value is (#629)
        if isinstance(k, int) and k.bit_length() > 1000:
            return f"an integer of {k.bit_length()} bits"
        # Only the exact types: a subclass's own __str__ may raise, which printed() catches
        if keep_keys and (k is None or type(k) in (bool, int, float)):
            return k
        return printed(k)

    def safe(value: object, depth: int, path: frozenset[int]) -> object:
        if depth > _MAX_DEPTH or budget.spent():
            return CUT
        if not class_reads(value):
            return UNPRINTABLE
        if value is None or isinstance(value, (bool, str)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else str(value)
        if isinstance(value, int):
            if value.bit_length() > 1000:
                return f"an integer of {value.bit_length()} bits"
            return int(value)  # an IntEnum or other subclass as a plain number
        if isinstance(value, Enum):
            return safe(value.value, depth + 1, path)
        if not isinstance(value, (Mapping, list, tuple, set, frozenset)):
            return printed(value)
        inner = _entered(value, path)
        if inner is None:
            return CYCLE
        if isinstance(value, Mapping):
            shown: dict[object, object] = {}
            for k, v in value.items():
                text = key(k)
                if not isinstance(text, str):  # a key keep_keys kept
                    shown[text] = safe(v, depth + 1, inner)
                    continue
                # A key whose text another took, such as "1" after 1, is suffixed (#589)
                shown[unique(text, shown)] = safe(v, depth + 1, inner)
            return shown
        return [safe(v, depth + 1, inner) for v in value]

    return safe(value, 0, frozenset())


def _kept_whole(value: object) -> bool:
    return False


def masked_by_name(value: object, kept: Callable[[object], bool] = _kept_whole) -> object:
    """``value`` with each item under a secret name ``[REDACTED]``: a mapping's value whose
    key names one by either of its texts (``key_name``, #694), and a namedtuple's field
    whose name does (#600), also inside a dataclass's fields, the dataclass then one of
    its type holding the masked fields (#798). For a log layer, read before the value is
    made JSON, where a namedtuple becomes a plain list and a key its ``str``, and both
    names are gone. The value itself when nothing is masked, so its JSON is as before.
    Walked as ``json_safe`` walks it: past its depth limit or node budget the rest is
    ``...``, and a container met again inside itself is ``[CYCLE]``, as it writes them,
    so the conversion after never walks into an unmasked copy. A cut once a dataclass's
    fields were read masks too: ``json_safe`` writes a dataclass's text whole, past any
    limit, and spends one value of its budget on it. An object
    whose ``__class__`` read raises, or a dataclass whose field read does, is left for it
    to write as its placeholder. A value ``kept`` holds, such as a registered
    scalar the conversion hands its own ``serialize=``, is left as it is: rebuilt with a
    ``[REDACTED]`` item, that code may refuse it and crash the run"""
    # Imported here, not at the top: _redact imports this module
    from ._redact import (
        CYCLE,
        REDACTED,
        _dataclass,
        _entered,
        _field_names,
        _fields,
        _is_dataclass,
        _items,
        _set,
        _tuple,
        key_name,
        secret_name,
    )

    budget = NodeBudget()
    hidden = False
    opened = False
    """Whether the walk has read a dataclass's fields, which json_safe counts as one value"""

    def masked() -> str:
        nonlocal hidden
        hidden = True
        return REDACTED

    def same(new: list[object], old: list[object]) -> bool:
        # Told by identity, never an item's own __eq__, which is user code
        return all(map(operator.is_, new, old, strict=True))

    def secret_key(key: object) -> bool:
        # A key whose __class__ read raises is written as [UNPRINTABLE], no secret name
        return class_reads(key) and secret_name(key_name(key))

    def walk(value: object, depth: int, path: frozenset[int]) -> object:
        nonlocal hidden
        if depth > _MAX_DEPTH or budget.spent():
            # A cut once a dataclass's fields were read masks, so the part past it is never
            # written in clear (#798): json_safe writes a dataclass's text whole, and spends
            # one value on it, so its budget may still reach what this walk cut after it
            hidden = hidden or opened
            return CUT
        if not class_reads(value):
            return value
        # Any Mapping, as json_safe walks one, such as a mappingproxy
        if not isinstance(value, (Mapping, list, tuple, set, frozenset)):
            # A dataclass instance, not its class, nor an Enum member with a dataclass
            # mixin, which is written as its value (#798)
            if isinstance(value, Enum) or not _is_dataclass(value) or kept(value):
                return value
            return fields(value, depth, path)
        if kept(value):
            return value
        inner = _entered(value, path)
        if inner is None:
            return CYCLE
        if isinstance(value, Mapping):
            pairs = list(value.items())
            # A list, not a generator: one frame per level, as the redaction walks take
            shown = [masked() if secret_key(k) else walk(v, depth + 1, inner) for k, v in pairs]
            if same(shown, [v for _, v in pairs]):
                return value
            return {k: new for (k, _), new in zip(pairs, shown, strict=True)}
        if isinstance(value, (list, set, frozenset)):
            old = list(value)
            new = [walk(v, depth + 1, inner) for v in old]
            if same(new, old):
                return value
            return new if isinstance(value, list) else _set(value, old, new)
        names = _field_names(value)
        # A namedtuple's items in storage order, as the scrub names them (#602)
        items = list(tuple.__iter__(value)) if names else _items(value)
        if items is None:  # a tuple subclass whose own __iter__ raises
            return value
        new = [
            masked() if i < len(names) and secret_name(names[i]) else walk(v, depth + 1, inner)
            for i, v in enumerate(items)
        ]
        return value if same(new, items) else _tuple(value, items, new)

    def fields(value: object, depth: int, path: frozenset[int]) -> object:
        nonlocal opened
        inner = _entered(value, path)
        if inner is None:
            return CYCLE
        # Each field read once, guarded: a field read is user code, such as a property
        # or the class's __getattribute__; one that raises leaves the value for the
        # conversion to write as its placeholder
        read = _fields(value)
        if read is None:
            return value
        old = list(read.values())
        opened = True
        new = [walk(v, depth + 1, inner) for v in old]
        # Masked inside: one of its type holding the masked fields, made without its
        # __init__, so json_safe still writes its text and to_jsonable its fields
        return value if same(new, old) else _dataclass(value, read, new)

    shown = walk(value, 0, frozenset())
    # Nothing masked: the value as it is, cut and cycles left to the conversion
    return shown if hidden else value


def unique(key: str, taken: Collection[object]) -> str:
    """``key``, or ``key#2``, ``#3``, and so on, the first that ``taken`` doesn't hold"""
    if key not in taken:
        return key
    n = 2
    while f"{key}#{n}" in taken:
        n += 1
    return f"{key}#{n}"


# REQ-F-007: CSI (colors, cursor movement), OSC (titles, links), other two-byte escapes,
# and a stray ESC
# A plain first word, capitalized: letters, joined by ', and a trailing , : or ;. A dash, a
# dot, a slash, an underscore, or a digit marks a program, a path, or an identifier, which
# keeps its case (``ansible-playbook``, ``out.json``, ``sort_key``)
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*[,:;]?")
# Of the escapes: OSC and the DCS, SOS, PM, and APC strings, whose text a terminal hides
# up to the terminator; CSI; and an ESC with its intermediates and final byte, such as the
# charset reset \x1b(B that ``tput sgr0`` writes, or \x1b7. Taking only the ESC out would
# leave (B or 7 as text where the terminal shows none, and a secret one splits whole on a
# terminal but not here (#277)
_ESCAPES = re.compile(
    r"\x1b[\]PX^_][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[ -/]*[0-~]?"
)
# REQ-F-016: a null byte or a lone surrogate is not valid UTF-8 text
_INVALID = re.compile(r"[\x00\ud800-\udfff]")
# The 8-bit forms of the escapes, which some terminals obey: \x9d opens an OSC and \x9b a
# CSI. A lone C1 control, such as NEL, is left for visible() to show
_C1 = re.compile(r"\x9d[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?|\x9b[0-?]*[ -/]*[@-~]")
# SGR, the one escape that only colors text
_SGR = re.compile(r"\x1b\[[0-9;:]*m")
# Controls a terminal still acts on once the escapes are gone: a bell, a backspace that
# overprints, a carriage return that rewrites the line. Tab and newline are text. The
# Unicode bidirectional embeddings, overrides, and isolates too: one in a value reorders
# how the rest of its line displays (#177). The marks (LRM, RLM, ALM) stay text, since
# right-to-left prose uses them and they reverse no run
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def strip_escapes(text: str) -> str:
    """``text`` without terminal escapes, 7-bit or C1 (REQ-F-007)"""
    return _C1.sub("", _ESCAPES.sub("", text))


def strip_7bit_escapes(text: str) -> str:
    """``text`` without its 7-bit terminal escapes, as ``clean`` takes them out; the C1
    forms stay"""
    return _ESCAPES.sub("", text)


def visible(text: str, keep: str = "", *, rewrite: bool = False) -> str:
    """``text`` with every control character but tab, newline, and those in ``keep``
    written as its escape (``\\x1b``, ``\\r``, ``\\u202e`` for a bidirectional override), as
    ``repr`` writes it: a line for a person shows what a value held, and the terminal acts
    on none of it. A carriage return in ``keep`` stays only as part of a CRLF, since a
    lone one rewrites the line, unless ``rewrite`` lets it, as a progress line printed to
    the terminal does"""

    def shown(match: re.Match[str]) -> str:
        char = match[0]
        crlf = rewrite or text.startswith("\n", match.end())
        if char in keep and (char != "\r" or crlf):
            return char
        if char == "\r":
            return "\\r"
        code = ord(char)
        return f"\\x{code:02x}" if code <= 0xFF else f"\\u{code:04x}"

    return _CONTROLS.sub(shown, text)


def terminal_text(text: str, *, color: bool, keep: str = "", rewrite: bool = False) -> str:
    """Text a person's terminal shows, from code that may style it: colors (SGR) stay when
    the run may color and every other escape goes, since only a color is presentation;
    other controls are shown as escapes, as in ``visible``"""
    if not color:
        return visible(strip_escapes(text), keep, rewrite=rewrite)
    colors = _SGR.findall(text)
    parts = [strip_escapes(part) for part in _SGR.split(text)]
    # Each part is free of ESC now, so the only ESC left starts a kept color
    joined = "".join(p + c for p, c in zip(parts, [*colors, ""], strict=True))
    return visible(joined, keep + "\x1b", rewrite=rewrite)


# An escape a write ends inside of, 7-bit or C1: print() may write one in two parts, and a
# child's output may arrive split across reads; the second part, cleaned on its own, would
# reach stderr as text (#105, #117). An OSC or a DCS-like string is held only within its
# line: a stray \x9d, as in mojibake, would otherwise take the next lines
_OPEN_ESCAPE = re.compile(
    r"(?:\x1b(?:[\]PX^_][^\x07\x1b\n]*\x1b?|\[[0-?]*[ -/]*|[ -/]+)?"
    r"|\x9d[^\x07\x1b\x9c\n]*\x1b?"
    r"|\x9b[0-?]*[ -/]*)\Z"
)
HELD_CAP = 4096
"""Characters of an unfinished escape held for the next write; past them it is cleaned as
it stands, and the rest of it arrives as text"""


def open_escape(text: str) -> int:
    """Where the unfinished escape ``text`` ends with starts, to be held until the next
    write completes it; ``len(text)`` when there is none, or it is past ``HELD_CAP``"""
    unfinished = _OPEN_ESCAPE.search(text)
    if unfinished is not None and len(text) - unfinished.start() <= HELD_CAP:
        return unfinished.start()
    return len(text)


def clean(value: object) -> object:
    """Every string value of a JSON value without terminal escapes, and valid UTF-8 once
    encoded: whatever a handler or a library returned, the envelope stays plain text. Keys
    are left alone, so two keys never collapse into one"""
    if isinstance(value, str):
        # The C1 forms stay: the envelope is ASCII JSON, so they are \u escapes on the wire
        return _INVALID.sub("\ufffd", _ESCAPES.sub("", value))
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value


# A last word no period may follow, which would read as part of it: a URL, a path, a
# quoted value, a flag, a number, or an identifier (``crm-backend``, ``sort_key``,
# ``1.4.0``, camelCase). A copied id or version must not carry the period
_CODE_TAIL = re.compile(r"^~|['\"`]$|[-_./\\:=\d]|[a-z][A-Z]")


def sentence(text: str, programs: Collection[str] = ()) -> str:
    """An error message as a complete sentence (REQ-C-013): a lowercase first word is
    capitalized and closing punctuation is added when missing. A first word that is a path,
    a file name, an identifier, or one of ``programs`` (``out.json``, ``sort_key``,
    ``ansible-playbook``, ``git``) keeps its case, since capitalizing it names another file
    or program, and a message ending in a path, URL, quoted value, flag, number, or
    identifier gets no period, which would read as part of it. Escapes go first, so a
    colored message is judged by its text."""
    text = _ESCAPES.sub("", text).strip()
    words = text.split()
    if not words:
        return text
    first = words[0]
    if text[:1].islower() and _WORD.fullmatch(first) and first.rstrip(",:;") not in programs:
        text = text[0].upper() + text[1:]
    if text[-1] not in ".!?" and not _CODE_TAIL.search(words[-1]):
        text += "."
    return text


RETRY_SUGGESTION = "retry the same command; it had no side effects"
"""The suggestion a retryable error gets when it names none"""
_RETRY = RETRY_SUGGESTION


def without_userinfo(url: str) -> str:
    """A URL with any ``user:password@`` removed, for a proxy named in an error"""
    parts = urlsplit(url)
    if parts.username is None and parts.password is None:
        return url
    # The host and port as written: an IPv6 host keeps its brackets, a bad port its text
    return urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


def proxy_without_userinfo(proxy: str) -> str:
    """A proxy setting with everything up to its last ``@`` removed. A proxy has no path,
    so any ``@`` ends a ``user:password``, even one holding the ``/``, ``?``, or ``#``
    that would end an ordinary URL's authority, or one written with no scheme"""
    scheme, sep, rest = proxy.partition("://")
    if not sep:
        scheme, rest = "", proxy
    return f"{scheme}{sep}{rest.rpartition('@')[2]}"


@dataclass(frozen=True, slots=True)
class NetworkContext:
    """How a failed network call went out (REQ-F-037): only the framework's own client
    sets it, so an error unrelated to the network never carries it"""

    url: str
    proxy_used: str | None
    """The proxy URL, userinfo removed; None, written as null, for a direct connection"""
    proxy_source: str | None
    """The variable or setting the proxy came from, such as ``HTTPS_PROXY``"""
    no_proxy: str | None
    ssl_verify: bool
    suggestion: str
    """A shell command that diagnoses the failure, such as ``curl -v <url>``"""
    status_code: int | None = None

    def __post_init__(self) -> None:
        if self.proxy_used is not None:
            object.__setattr__(self, "proxy_used", proxy_without_userinfo(self.proxy_used))
        if not self.suggestion:
            raise RegistrationError("NetworkContext needs a diagnostic command in suggestion")

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {
            "url": without_userinfo(self.url),
            "proxy_used": self.proxy_used,
            "no_proxy": self.no_proxy,
            "ssl_verify": self.ssl_verify,
            "suggestion": self.suggestion,
        }
        if self.proxy_source is not None:
            out["proxy_source"] = self.proxy_source
        if self.status_code is not None:
            out["status_code"] = self.status_code
        return out


class RedirectReason(StrEnum):
    """Why a command path redirects, in ``error.redirect.reason``"""

    RENAMED = "renamed"
    RESTRUCTURED = "restructured"
    DEPRECATED = "deprecated"
    TYPO_CORRECTED = "typo_corrected"


@dataclass(frozen=True, slots=True)
class Redirect:
    """``error.redirect`` of exit 13: the invocation to run instead, verbatim"""

    command: str
    permanent: bool
    reason: RedirectReason

    def to_json(self) -> dict[str, object]:
        return {"command": self.command, "permanent": self.permanent, "reason": self.reason.value}


@dataclass(frozen=True, slots=True)
class ErrorDetail:
    code: str
    message: str
    retryable: bool
    detail: str | None = None
    cause: str | None = None
    context: Mapping[str, object] = field(default_factory=dict)
    suggestion: str | None = None
    fix_command: str | None = None
    retry_after_ms: int | None = None
    fix_required: str | None = None
    phase: str | None = None
    errors: Sequence[Mapping[str, object]] | None = None
    """Every validation failure of the run (REQ-F-015); present on validation errors only"""
    alternatives: Sequence[Mapping[str, str]] | None = None
    """Flags that replace an editor the run could not open (REQ-F-055)"""
    hint: str | None = None
    """The flag that avoids this failure, such as ``--input-file`` (REQ-F-054)"""
    auth_methods: Sequence[Mapping[str, str]] | None = None
    """Ways to log in without a browser, such as a token variable (REQ-O-033)"""
    retries_exhausted: int | None = None
    """Retries ``ctx.retry`` made before giving up (REQ-F-078)"""
    retry_strategy: RetryStrategy | None = None
    """How to space retries; retryable errors only (REQ-C-014)"""
    conflict_id: str | None = None
    """The id of the resource that already exists (REQ-C-028)"""
    refresh_command: str | None = None
    """The command that renews expired credentials (REQ-F-063)"""
    expires_at: str | None = None
    """ISO 8601 UTC time the credentials expired (REQ-F-063)"""
    required_permission: str | None = None
    """The first scope the credential lacks (REQ-F-063)"""
    network_context: NetworkContext | None = None
    """How a failed network call went out; set only by the framework (REQ-F-037)"""
    redirect: Redirect | None = None
    """The replacement invocation of exit 13 (REDIRECTED)"""
    corrected_input: str | None = None
    """Strict JSON the malformed input was repaired to, for ``INVALID_JSON`` (REQ-F-059)"""
    _programs: frozenset[str] = field(default=frozenset(), repr=False, compare=False)
    """Programs the command declares: one that opens the message keeps its case
    (REQ-C-013); not part of the envelope"""
    _external: frozenset[str] = field(default=frozenset(), repr=False, compare=False)
    """Context keys whose values came from outside the tool, ``treaty.External``: masked
    as external data is, and the context tagged (REQ-F-035); not part of the envelope"""
    _log_context: Mapping[str, object] | None = field(default=None, repr=False, compare=False)
    """``context`` as the stderr lines read it, its values masked by name before they were
    made JSON (``masked_by_name``, #600); None when that is ``context`` itself. A key
    ``_external`` names is read from ``context``, which ``_protect`` masks. Not part of the
    envelope"""

    def __post_init__(self) -> None:
        # One place, so framework and author messages alike read as sentences (REQ-C-013)
        object.__setattr__(self, "message", sentence(self.message, self._programs))
        if not self._external <= self.context.keys():
            missing = ", ".join(sorted(self._external - self.context.keys()))
            raise RegistrationError(f"error: external context keys {missing} are not in context")
        if self.errors is not None:
            items = [
                {**e, "message": sentence(str(e["message"]))} if "message" in e else e
                for e in self.errors
            ]
            object.__setattr__(self, "errors", tuple(items))
        if self.suggestion is None and (self.retryable or self.fix_required is not None):
            # A recoverable error always names its next step
            object.__setattr__(self, "suggestion", self.fix_required or _RETRY)

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.detail is not None:
            out["detail"] = self.detail
        if self.cause is not None:
            out["cause"] = self.cause
        if self.context:
            out["context"] = json_safe(dict(self.context))
        if self.suggestion is not None:
            out["suggestion"] = self.suggestion
        if self.fix_command is not None:
            out["fix_command"] = self.fix_command
        if self.retry_after_ms is not None:
            out["retry_after_ms"] = self.retry_after_ms
        if self.retry_strategy is not None:
            out["retry_strategy"] = self.retry_strategy.value
        for name in ("conflict_id", "refresh_command", "expires_at", "required_permission"):
            value = getattr(self, name)
            if value is not None:
                out[name] = value
        if self.network_context is not None:
            out["network_context"] = self.network_context.to_json()
        if self.redirect is not None:
            out["redirect"] = self.redirect.to_json()
        if self.corrected_input is not None:
            out["corrected_input"] = self.corrected_input
        if self.fix_required is not None:
            out["fix_required"] = self.fix_required
        if self.retries_exhausted is not None:
            out["retries_exhausted"] = self.retries_exhausted
        if self.hint is not None:
            out["hint"] = self.hint
        if self.phase is not None:
            out["phase"] = self.phase
        if self.errors is not None:
            out["errors"] = [json_safe(dict(e)) for e in self.errors]
        if self.alternatives is not None:
            out["alternatives"] = [dict(a) for a in self.alternatives]
        if self.auth_methods is not None:
            out["auth_methods"] = [dict(a) for a in self.auth_methods]
        return out


@dataclass(frozen=True, slots=True)
class WarningDetail:
    code: str
    message: str
    context: Mapping[str, object] = field(default_factory=dict)
    _log_context: Mapping[str, object] | None = field(default=None, repr=False, compare=False)
    """``context`` as a log layer writes it, its values masked by name before they were
    made JSON (``masked_by_name``, #600); None when that is ``context`` itself. Not part
    of the envelope"""

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {"code": self.code, "message": self.message}
        if self.context:
            out["context"] = dict(self.context)
        return out


ENVELOPE_SCHEMA_VERSION = "1.0"
"""``meta.schema_version`` of a response no command answered, such as an unknown command"""


@dataclass(frozen=True, slots=True)
class Meta:
    """The framework's ``meta`` keys: volatile by definition, so ``data`` stays safe to
    cache and diff (REQ-F-021). Optional keys are absent, never null."""

    duration_ms: int
    request_id: str | None
    """None under ``--stable-output``, which leaves it out (REQ-O-007)"""
    command: str
    """The command's path as the manifest keys it, or the app name when none resolved"""
    timestamp: str | None
    """ISO 8601 UTC time the invocation started; None under ``--stable-output``"""
    schema_version: str
    """``MAJOR.MINOR`` of the command's output contract, or of the one pinned"""
    tool_version: str
    cwd: str
    """The working directory, as ``pwd`` prints it"""
    trace_id: str | None = None
    """``TOOL_TRACE_ID``, when set"""
    project_root: str | None = None
    """The directory holding a ``project_root=`` marker, when one was found"""
    retries: int = 0
    """Retries ``ctx.retry`` made; 0 is left out"""
    seq: int | None = None
    """A stream event's position, from 1; on a stream's last line, the events delivered
    (REQ-O-004)"""
    end: bool | None = None
    """True on a stream's summary line"""
    total: int | None = None
    """A stream's event count: on its summary line, and on the buffered answer that
    ``--no-stream`` and ``App.call`` collect"""
    effects: Mapping[str, int] | None = None
    """A mutating stream's count of events per ``effect`` value (REQ-O-004)"""
    dry_run: bool | None = None
    """Whether nothing was applied: a preview, a dry run, or a ``safe_default`` run
    without ``--live`` (REQ-O-048)"""
    partial: bool | None = None
    """On a failed or cancelled stream, cancellation, or exec plan, whether some of the
    work was done first"""

    def __post_init__(self) -> None:
        if self.effects is not None and not isinstance(self.effects, _Counts):
            # Read-only and hashable, as every other field is
            object.__setattr__(self, "effects", _counts({"effects": self.effects}, None))

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {
            "duration_ms": self.duration_ms,
            "command": self.command,
            "schema_version": self.schema_version,
            "tool_version": self.tool_version,
            "cwd": self.cwd,
        }
        if self.request_id is not None:
            out["request_id"] = self.request_id
        if self.timestamp is not None:
            out["timestamp"] = self.timestamp
        if self.trace_id is not None:
            out["trace_id"] = self.trace_id
        if self.project_root is not None:
            out["project_root"] = self.project_root
        if self.retries:
            out["retries"] = self.retries
        out.update(stream_meta(self))
        return out


_STREAM_KEYS = frozenset({"seq", "end", "total", "effects", "dry_run", "partial"})
"""The optional ``meta`` keys ``Meta`` declares beside the ones every envelope has"""
_META_KEYS = frozenset(f.name for f in dataclasses.fields(Meta))


def stream_meta(meta: Meta) -> dict[str, object]:
    """The keys a stream, a dry run, or a partial run adds to ``meta``, as JSON"""
    out: dict[str, object] = {}
    if meta.seq is not None:
        out["seq"] = meta.seq
    if meta.end is not None:
        out["end"] = meta.end
    if meta.total is not None:
        out["total"] = meta.total
    if meta.effects is not None:
        out["effects"] = dict(meta.effects)
    if meta.dry_run is not None:
        out["dry_run"] = meta.dry_run
    if meta.partial is not None:
        out["partial"] = meta.partial
    return out


def absorb_meta(meta: Meta, keys: Mapping[str, object]) -> tuple[Meta, dict[str, object]]:
    """``meta`` with the keys it declares taken from ``keys``, and the keys left over for
    ``Envelope.extra_meta``; a declared key of the wrong type raises"""
    absorbed = dataclasses.replace(
        meta,
        seq=_whole(keys, "seq", meta.seq),
        end=_flag(keys, "end", meta.end),
        total=_whole(keys, "total", meta.total),
        effects=_counts(keys, meta.effects),
        dry_run=_flag(keys, "dry_run", meta.dry_run),
        partial=_flag(keys, "partial", meta.partial),
    )
    return absorbed, {k: v for k, v in keys.items() if k not in _STREAM_KEYS}


def _whole(keys: Mapping[str, object], key: str, default: int | None) -> int | None:
    if key not in keys:
        return default
    value = keys[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RegistrationError(f"envelope: meta.{key} must be a whole number, got {value!r}")
    return value


def _flag(keys: Mapping[str, object], key: str, default: bool | None) -> bool | None:
    if key not in keys:
        return default
    value = keys[key]
    if not isinstance(value, bool):
        raise RegistrationError(f"envelope: meta.{key} must be a boolean, got {value!r}")
    return value


def _counts(
    keys: Mapping[str, object], default: Mapping[str, int] | None
) -> Mapping[str, int] | None:
    if "effects" not in keys:
        return default
    value = keys["effects"]
    if not isinstance(value, Mapping) or not all(
        isinstance(k, str) and isinstance(n, int) and not isinstance(n, bool) and n >= 0
        for k, n in value.items()
    ):
        raise RegistrationError(f"envelope: meta.effects must count effects, got {value!r}")
    return _Counts(value)


class _Counts(Mapping[str, int]):
    """``meta.effects`` read-only and hashable, so ``Meta`` stays hashable; it equals the
    dict it was made from and keeps its order"""

    __slots__ = ("_items",)

    def __init__(self, counts: Mapping[str, int]) -> None:
        self._items = dict(counts)

    def __getitem__(self, key: str) -> int:
        return self._items[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __hash__(self) -> int:
        return hash(frozenset(self._items.items()))

    def __repr__(self) -> str:
        return repr(self._items)


@dataclass(frozen=True, slots=True)
class Envelope:
    exit_code: int
    data: object
    error: ErrorDetail | None
    meta: Meta
    warnings: Sequence[WarningDetail] = ()
    extra_meta: Mapping[str, object] = field(default_factory=dict)
    """The ``meta`` keys ``Meta`` does not declare, such as ``pagination``; a key it
    declares, such as a stream's ``effects`` or ``total``, is refused here"""
    _tagged: bool = field(default=False, repr=False, compare=False)
    """``data`` carries the trust tags of external content, which plain output prints as
    one line instead (#198); not part of the envelope"""
    _data_type: object = field(default=object, repr=False, compare=False)
    """What a failure's ``data`` is an instance of, for its ``Out`` declarations to
    protect it (#322): the shape of an exit's data, or the output type of a preview; a
    success's is the command's output type. Not part of the envelope"""

    def __post_init__(self) -> None:
        if (self.exit_code == 0) != (self.error is None):
            raise RegistrationError("envelope: error must be present exactly when exit_code != 0")
        if self.data is not None and not isinstance(self.data, (dict, list)):
            raise RegistrationError("envelope: data must be an object, array, or null")
        declared = sorted(_META_KEYS.intersection(self.extra_meta))
        if declared:
            raise RegistrationError(
                f"envelope: extra_meta holds {', '.join(declared)}, which Meta declares"
            )

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def cleaned(self) -> Envelope:
        """``data`` as ``clean`` leaves it; the rest is cleaned by ``to_json``"""
        return dataclasses.replace(self, data=clean(self.data))

    def to_json(self) -> dict[str, object]:
        meta: dict[str, object] = {"exit_code": self.exit_code, **self.meta.to_json()}
        meta.update(self.extra_meta)
        return {
            "ok": self.ok,
            # Cleaned once in cleaned(), before the byte cap serializes it again and again
            "data": self.data,
            "error": None if self.error is None else clean(self.error.to_json()),
            "warnings": clean([w.to_json() for w in self.warnings]),
            "meta": clean(meta),
        }


def with_meta(envelope: Envelope, keys: Mapping[str, object]) -> Envelope:
    """``envelope`` with ``keys`` added to its ``meta``: a key ``Meta`` declares sets that
    field, any other lands in ``extra_meta``"""
    meta, extra = absorb_meta(envelope.meta, keys)
    return dataclasses.replace(envelope, meta=meta, extra_meta={**envelope.extra_meta, **extra})


def added_meta(envelope: Envelope) -> dict[str, object]:
    """Every ``meta`` key a response added to the ones every envelope has"""
    return {**stream_meta(envelope.meta), **envelope.extra_meta}


def serialize(envelope: Envelope) -> str:
    return json.dumps(envelope.to_json(), separators=(",", ":"), sort_keys=True)


_LINE_END = "\n"


def written_size(envelope: Envelope) -> int:
    """Bytes ``write_envelope`` puts on stdout for ``envelope``: the JSON line and its
    newline, which ``--max-output`` bounds (REQ-F-052)"""
    return len(serialize(envelope).encode()) + len(_LINE_END)


def write_envelope(envelope: Envelope, stream: IO[str]) -> None:
    stream.write(serialize(envelope))
    stream.write(_LINE_END)
    stream.flush()
