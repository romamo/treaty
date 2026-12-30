# Development rules

The coding rules for this repository. Every change follows them, whoever makes it: a person, Claude Code (`CLAUDE.md` imports this file) or another agent (`AGENTS.md` points here). Rules specific to this repository are at the end.

## Development environment

- **Command runner**: run Python through `uv run`, never a bare `python`
- **Python version**: a new project uses the latest stable Python (currently 3.15) when every dependency ships wheels for it; otherwise the newest version they all support. An existing project moves to it with a planned dependency bump, not a separate migration, and sets `encoding=` explicitly where file or subprocess I/O relied on the old locale default (UTF-8 is the default since 3.15)
- **Temporary files**: put them in the `tmp/` folder at the repository root, never anywhere else

## Code quality and exception handling

- **Fail fast**: never `except Exception` or a bare `except`, and never swallow an error
- **No placeholders**: never add a placeholder or `raise NotImplementedError`
- **Strict validation**: validation is strict and fails at once on malformed input

## Types and domain modeling

- **No primitive obsession**: domain concepts are strict value objects, not bare `str` or `int`
- **No wide types inside**: internal logic takes the base value object, never a wide union such as `date | str`; unions belong only at system boundaries (protocols, models, entry points)
- **Strict yet flexible at the boundary**: models and interfaces may accept a primitive in the type hint (`VO | str`) and coerce it to the value object. For mypy, write such unions under `TYPE_CHECKING` and name them with the namespace pattern (`VO.Input`), not a sibling name like `VOInput`
- **Minimal documentation**: keep examples and documentation snippets as simple as possible

## Dependency integrity

- **No monkeypatching**, in any form, tests included
- **Never edit `.venv`**: to try an unreleased version of a dependency, use a proper release, a local path dependency or a git dependency, never an edit to its installed copy

## GitHub

- **No new repositories**: never create a GitHub repository; the maintainer creates them

## This repository

The settled decisions in `DECISIONS.md` refine the rules above; where they differ, the decision wins.

- **Broad catches around user code** (D-2): `except Exception` or `BaseException` appears only around user code (the handler, `__post_init__`, a scalar's `parse=` or `serialize=`, renderers, hooks) or to re-raise on another thread, each marked `# noqa: BLE001 - <reason>`; everywhere else, fail fast with specific exception types
- **Python 3.14 is the floor** (D-3): `requires-python` stays `>=3.14`; the latest-Python rule above doesn't raise it
- **One hook, no other monkeypatching** (D-21, D-23): while a handler runs, treaty may set `warnings.showwarning` to report a forgotten `await` as `UNAWAITED_COROUTINE`, and puts the previous hook back after; in the same window it may append one `gc.callbacks` entry, so a coroutine the garbage collector frees is reported in no run, and removes it after; no other global is replaced or registered at runtime, in `src` or tests
- **A plan allows the package folder** (D-24): the `- Files:` line of an implement verdict lists `src/treaty/` and `tests/` as folders, with the closing slash, whenever the work changes the package, and every other path by name; the plan's steps still say which modules it expects to change, and a reviewer reports a changed module the issue doesn't need
