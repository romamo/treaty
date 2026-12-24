# treaty

## Mission

treaty is a Python CLI framework that makes command-line tools safe and cheap for AI agents to call, by implementing the CLI Agent Spec

## Users

- U-1: Python developers building CLIs that AI agents call
- U-2: AI agents, and the people who build them, that discover and drive treaty-built CLIs
- U-3: Maintainers moving an existing CLI onto the CLI Agent Spec

## Goals

- G-2: A stable 1.0 with a frozen public API, semver after it
- G-5: Held: CI on a pull request stays fast enough for an agent to wait on it. Threshold: median at most 3 minutes and p90 at most 10 minutes over the last 14 days, per head commit from its first run's start to its last run's end. Source: pull-request runs of the CI workflow, read by the portfolio's morning brief

## Non-goals

- N-1: Runtime dependencies in core
- N-2: Python below 3.14
- N-3: Exposing argparse or any parser objects in the public API
- N-4: Mounting App instances as sub-apps
- N-5: New capabilities while treaty is in maintenance (since 2026-12-23): work is fixes, security, compatibility, and what a CLI already built on treaty needs

## Quality bar

- Q-1: Zero runtime dependencies in core
- Q-2: Every exit writes the JSON envelope; every exit code is declared
- Q-3: ruff, strict mypy, and the tests pass; each spec requirement has a test or a conformance check
- Q-4: After 1.0, a breaking change ships only in a major version, with a changelog entry on how to migrate
