"""An app's commands by path. A built-in is entered by its path alone and built on first
use, so a run of an app command neither builds nor loads the built-ins it does not call."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from typing import TYPE_CHECKING

from ._values import CommandPath

if TYPE_CHECKING:
    from ._command import Command

AUDIT_LOG_PATH = CommandPath("audit-log")
CHANGELOG_PATH = CommandPath("changelog")
CLEANUP_PATH = CommandPath("cleanup")
COMPLETION_PATH = CommandPath("completion")
DOCTOR_PATH = CommandPath("doctor")
GENERATE_SKILLS_PATH = CommandPath("generate-skills")
MCP_VALIDATE_PATH = CommandPath("mcp-validate")
STATUS_PATH = CommandPath("status")

type Build = Callable[[], object]
"""Registers a deferred command through ``App.command``"""


class CommandTable(MutableMapping[CommandPath, "Command"]):
    """Paths in registration order. Reading a deferred command builds it; the paths, their
    count, and ``declared()`` build nothing"""

    def __init__(self) -> None:
        self._entries: dict[CommandPath, Command | Build] = {}
        self._building: set[CommandPath] = set()
        self._lock = threading.RLock()  # mcp serve reads the table from several threads

    def defer(self, path: CommandPath, build: Build) -> None:
        """Enter ``path``, whose command ``build`` registers when it is first read"""
        self._entries[path] = build

    def building(self, path: CommandPath) -> bool:
        """Whether this thread is building the deferred command at ``path``"""
        with self._lock:
            return path in self._building

    def declared(self) -> Mapping[CommandPath, Command]:
        """The commands already built, every app command among them. A deferred built-in
        declares no secret, environment variable, format, redirect, or fix of its own, so a
        rule about those reads this instead of building it"""
        return {p: e for p, e in self._entries.items() if not callable(e)}

    def __getitem__(self, path: CommandPath) -> Command:
        entry = self._entries[path]
        if not callable(entry):
            return entry
        with self._lock:
            entry = self._entries[path]  # another thread may have built it meanwhile
            if callable(entry):
                self._building.add(path)
                try:
                    entry()
                finally:
                    self._building.discard(path)
                entry = self._entries[path]
                assert not callable(entry), f"{path} registered no command"
            return entry

    def __setitem__(self, path: CommandPath, command: Command) -> None:
        self._entries[path] = command

    def __delitem__(self, path: CommandPath) -> None:
        del self._entries[path]

    def __contains__(self, path: object) -> bool:
        return path in self._entries

    def __iter__(self) -> Iterator[CommandPath]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)
