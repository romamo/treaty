"""``treaty-mcp module:app`` ends as an app's own ``mcp serve`` does (REQ-C-032, D-13,
#418): closing stdin exits 0 with no envelope, and SIGINT exits 130 and SIGTERM 143 with
the CANCELLED envelope on the last line of stderr, while stdin stays open."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import needs_posix_signals, spec_validator
from test_mcp_serve import Server

pytest.importorskip("mcp")

TREATY_MCP = [
    "-c",
    "import sys; from treaty._mcp import main; sys.exit(main())",
    "fixture_treaty_mcp_app:app",
]


@pytest.fixture
def server(tmp_path: Path) -> Server:
    started = Server([], tmp_path, command=TREATY_MCP)
    started.initialize()
    answer = started.request("tools/call", {"name": "ping", "arguments": {}})
    assert answer["result"]["structuredContent"]["data"] == {"pong": "yes"}  # type: ignore[index]
    return started


def assert_only_the_protocol_on_stdout(server: Server) -> None:
    assert server.lines
    for line in server.lines:
        assert json.loads(line)["jsonrpc"] == "2.0"


def test_closing_stdin_exits_0_with_no_envelope_on_stderr(server: Server) -> None:
    assert server.close() == 0, server.stderr()
    assert server.json_lines() == [], server.stderr()
    assert "ping printed this" in server.stderr()  # the stray print reached stderr
    assert "Traceback" not in server.stderr()
    assert_only_the_protocol_on_stdout(server)


@needs_posix_signals
@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_a_signal_stops_the_server_with_128_plus_n_and_the_envelope_last(
    server: Server, sig: signal.Signals, code: int
) -> None:
    """Stdin stays open: the signal alone stops the server, which the stdin reader and the
    server thread never hold up"""
    server.proc.send_signal(sig)
    assert server.wait() == code, server.stderr()
    envelope = server.envelope()
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "CANCELLED"  # type: ignore[index]
    assert envelope["error"]["context"]["signal"] == sig.name  # type: ignore[index]
    assert envelope["meta"]["exit_code"] == code  # type: ignore[index]
    assert server.json_lines()[-1] == server.stderr().strip().splitlines()[-1]
    assert "Traceback" not in server.stderr()
    assert_only_the_protocol_on_stdout(server)


# One resolved format for failures and signals alike: TREATY_FORMAT, else JSON off a
# terminal, as mcp serve resolves its own (D-18, #504)

HERE = Path(__file__).resolve().parent


def _answers_in(form: str, stderr: str, code: str, exit_code: int) -> None:
    """Under plain, the plain-text error, no JSON line; in JSON mode, the envelope on
    stderr's last line"""
    if form == "plain":
        assert [line for line in stderr.splitlines() if line.startswith("{")] == [], stderr
        assert f"treaty-mcp: {code}: " in stderr
    else:
        envelope = json.loads(stderr.strip().splitlines()[-1])
        spec_validator("response-envelope").validate(envelope)
        assert envelope["ok"] is False
        assert envelope["error"]["code"] == code
        assert envelope["meta"]["exit_code"] == exit_code
    assert "Traceback" not in stderr


def _treaty_mcp(args: list[str], form: str | None, **kw: Any) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("TREATY_FORMAT", "FORCE_COLOR")}
    if form is not None:
        env["TREATY_FORMAT"] = form
    return subprocess.run(
        [sys.executable, *TREATY_MCP[:2], *args],
        cwd=HERE,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **kw,
    )


@pytest.mark.parametrize("form", ["plain", "json", None])
@pytest.mark.parametrize(
    ("args", "code", "exit_code"),
    [
        ([], "ARG_ERROR", 2),
        (["fixture_treaty_mcp_app:app", "--bogus"], "ARG_ERROR", 2),
        (["no_such_module_for_treaty_mcp:app"], "NOT_FOUND", 2),
        (["fixture_mcp_bind_app:app"], "MCP_BIND_NEEDS_SERVE", 4),
    ],
)
def test_a_failure_before_serving_answers_in_the_resolved_format(
    form: str | None, args: list[str], code: str, exit_code: int
) -> None:
    done = _treaty_mcp(args, form, stdin=subprocess.DEVNULL)
    assert done.returncode == exit_code, done.stderr
    assert done.stdout == ""
    _answers_in(form or "json", done.stderr, code, exit_code)  # stdout is a pipe: JSON


@pytest.mark.skipif(sys.platform == "win32", reason="no preexec_fn to start with stdin closed")
@pytest.mark.parametrize("form", ["plain", "json"])
def test_a_closed_stdin_answers_in_the_resolved_format(form: str) -> None:
    done = _treaty_mcp(["fixture_treaty_mcp_app:app"], form, preexec_fn=lambda: os.close(0))
    assert done.returncode == 4, done.stderr
    assert done.stdout == ""
    _answers_in(form, done.stderr, "STDIN_CLOSED", 4)


@needs_posix_signals
@pytest.mark.parametrize("form", ["plain", "json"])
@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_a_signal_answers_in_the_resolved_format(
    tmp_path: Path, form: str, sig: signal.Signals, code: int
) -> None:
    started = Server([], tmp_path, env={"TREATY_FORMAT": form}, command=TREATY_MCP)
    try:
        started.initialize()
        started.request("tools/list")
        started.proc.send_signal(sig)
        assert started.wait() == code, started.stderr()
    finally:
        if started.proc.poll() is None:
            started.proc.kill()
            started.wait()
    _answers_in(form, started.stderr(), "CANCELLED", code)
    assert_only_the_protocol_on_stdout(started)
