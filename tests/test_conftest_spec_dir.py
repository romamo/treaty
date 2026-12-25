"""The spec checkout lookup behind ``spec_validator`` (#518): from a linked worktree the
sibling ``cli-agent-ergonomics`` sits beside the main checkout, not beside the worktree"""

import os
import subprocess
from pathlib import Path

import pytest
from conftest import WINDOWS, find_spec_dir, spec_skip_reason

GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
# Without the GIT_* variables git exports to a hook (GIT_DIR, GIT_INDEX_FILE...), which would
# point the temp repositories' commands at the repository running the tests
OUTER = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "TREATY_SPEC_DIR"}


def git(*args: str) -> None:
    subprocess.run([*GIT, *args], check=True, capture_output=True, encoding="utf-8", env=OUTER)


def make_spec(path: Path) -> Path:
    (path / "schemas").mkdir(parents=True)
    return path


def plain_env(tmp_path: Path) -> dict[str, str]:
    env = dict(OUTER)
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
    return env


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A main checkout under ``tmp_path/main`` and a linked worktree inside its
    ``.claude/worktrees``, as the agent tooling lays them out"""
    main = tmp_path / "main"
    git("init", "-q", str(main))
    git("-C", str(main), "commit", "-q", "--allow-empty", "-m", "init")
    linked = main / ".claude" / "worktrees" / "agent"
    git("-C", str(main), "worktree", "add", "-q", "--detach", str(linked))
    return linked


def test_linked_worktree_finds_the_spec_beside_the_main_checkout(
    tmp_path: Path, worktree: Path
) -> None:
    spec = make_spec(tmp_path / "cli-agent-ergonomics")

    lookup = find_spec_dir(worktree, plain_env(tmp_path))

    assert lookup.found == spec.resolve()


def test_env_override_wins(tmp_path: Path, worktree: Path) -> None:
    make_spec(tmp_path / "cli-agent-ergonomics")
    named = make_spec(tmp_path / "elsewhere")

    lookup = find_spec_dir(worktree, {**plain_env(tmp_path), "TREATY_SPEC_DIR": str(named)})

    assert lookup.found == named
    assert lookup.tried == (named,)


def test_missing_env_override_does_not_fall_back(tmp_path: Path, worktree: Path) -> None:
    make_spec(tmp_path / "cli-agent-ergonomics")
    named = tmp_path / "missing"

    lookup = find_spec_dir(worktree, {**plain_env(tmp_path), "TREATY_SPEC_DIR": str(named)})

    assert lookup.found is None
    assert lookup.tried == (named,)


def test_outside_a_repository_falls_back_to_the_sibling(tmp_path: Path) -> None:
    root = tmp_path / "treaty"
    root.mkdir()
    spec = make_spec(tmp_path / "cli-agent-ergonomics")

    lookup = find_spec_dir(root, plain_env(tmp_path))

    assert lookup.found == spec


@pytest.mark.skipif(WINDOWS, reason="Windows resolves executables from the parent's PATH")
def test_without_git_falls_back_to_the_sibling(tmp_path: Path) -> None:
    root = tmp_path / "treaty"
    root.mkdir()
    spec = make_spec(tmp_path / "cli-agent-ergonomics")
    empty = tmp_path / "bin"
    empty.mkdir()

    lookup = find_spec_dir(root, {**plain_env(tmp_path), "PATH": str(empty)})

    assert lookup.found == spec


def test_a_miss_names_every_path_tried(tmp_path: Path, worktree: Path) -> None:
    lookup = find_spec_dir(worktree, plain_env(tmp_path))

    assert lookup.found is None
    beside_main = (tmp_path / "cli-agent-ergonomics").resolve()
    beside_worktree = worktree.parent / "cli-agent-ergonomics"
    assert lookup.tried == (beside_main, beside_worktree)
    reason = spec_skip_reason(lookup)
    assert str(beside_main) in reason
    assert str(beside_worktree) in reason
    assert "TREATY_SPEC_DIR" in reason
