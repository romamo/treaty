"""An app's own ``mcp serve`` (#239): startup flags, failures before serving on stderr,
the protocol alone on stdout, a clean stop on EOF with no envelope, and a signal's exit
130 or 143 with the CANCELLED envelope on stderr (REQ-C-032, #415)."""

import json
import os
import queue
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import needs_posix_signals

from treaty import App, Ctx, Flag, McpServe, RegistrationError

pytest.importorskip("mcp")

HERE = Path(__file__).resolve().parent
SERVECTL = HERE / "fixture_mcp_serve_app.py"
TOKEN = "gw-secret-0123456789"
WAIT = 30.0


class Server:
    """``servectl mcp serve`` (or ``script``'s, or ``command``, the interpreter's
    arguments, as for ``treaty-mcp``) in a subprocess: JSON-RPC lines in on stdin, out on
    stdout, each stdout line kept for the check that nothing else ever reaches it"""

    def __init__(
        self,
        args: list[str],
        tmp: Path,
        env: dict[str, str] | None = None,
        stdout: int = subprocess.PIPE,
        script: Path = SERVECTL,
        command: list[str] | None = None,
    ) -> None:
        self.stderr_path = tmp / "stderr.txt"
        self.audit = tmp / "audit.jsonl"
        environ = {k: v for k, v in os.environ.items() if not k.startswith("SERVECTL_")}
        environ |= {"SERVECTL_AUDIT_LOG": str(self.audit), **(env or {})}
        environ.pop("FORCE_COLOR", None)
        self._err = self.stderr_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, *(command or [str(script), "mcp", "serve", *args])],
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=self._err,
            cwd=HERE,
            env=environ,
        )
        self.lines: list[bytes] = []
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        if self.proc.stdout is not None:
            threading.Thread(target=self._pump, daemon=True).start()
        self._id = 0

    def _pump(self) -> None:
        stdout = self.proc.stdout
        assert stdout is not None
        for line in iter(stdout.readline, b""):
            self.lines.append(line)
            self._queue.put(line)
        self._queue.put(None)

    def send(self, message: dict[str, object]) -> None:
        stdin = self.proc.stdin
        assert stdin is not None
        stdin.write(json.dumps(message).encode() + b"\n")
        stdin.flush()

    def request(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
        self._id += 1
        message: dict[str, object] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        while True:
            line = self._queue.get(timeout=WAIT)
            assert line is not None, "the server closed stdout before answering"
            answer = json.loads(line)
            if answer.get("id") == self._id:
                assert isinstance(answer, dict)
                return answer

    def initialize(self) -> dict[str, object]:
        answer = self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1.0"},
            },
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return answer

    def close(self) -> int:
        """Close stdin, the client leaving, and wait for the exit code"""
        stdin = self.proc.stdin
        assert stdin is not None
        stdin.close()
        return self.wait()

    def wait(self) -> int:
        code = self.proc.wait(timeout=WAIT)
        self._err.close()
        return code

    def stderr(self) -> str:
        return self.stderr_path.read_text(encoding="utf-8")

    def json_lines(self) -> list[str]:
        """The stderr lines that are JSON objects: none after a clean shutdown"""
        return [line for line in self.stderr().splitlines() if line.lstrip().startswith("{")]

    def envelope(self) -> dict[str, object]:
        """The run's envelope: the last stderr line"""
        last = self.stderr().strip().splitlines()[-1]
        loaded = json.loads(last)
        assert isinstance(loaded, dict)
        return loaded

    def audit_entries(self) -> list[dict[str, object]]:
        if not self.audit.exists():
            return []
        return [json.loads(line) for line in self.audit.read_text().splitlines()]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    return root


@pytest.fixture
def server(tmp_path: Path, project: Path) -> Iterator[Server]:
    started = Server(["--project", str(project)], tmp_path, env={"SERVECTL_TOKEN": TOKEN})
    yield started
    if started.proc.poll() is None:
        started.proc.kill()
        started.wait()


def _result(answer: dict[str, object]) -> dict[str, object]:
    result = answer.get("result")
    assert isinstance(result, dict), answer
    return result


def test_serves_the_commands_and_only_the_protocol_reaches_stdout(server: Server) -> None:
    init = _result(server.initialize())
    assert init["serverInfo"] == {"name": "servectl", "version": "1.2.0"}
    tools = _result(server.request("tools/list"))["tools"]
    assert isinstance(tools, list)
    names = {t["name"] for t in tools}
    assert {"echo", "ping", "manifest"} <= names
    assert "mcp_serve" not in names  # the server is no tool of its own
    called = _result(server.request("tools/call", {"name": "echo", "arguments": {"text": "hi"}}))
    assert called["isError"] is False
    assert called["structuredContent"]["data"] == {"text": "hi"}  # type: ignore[index]
    assert server.close() == 0
    # Every stdout line is a JSON-RPC message: the handler's print() and its write to
    # descriptor 1 went to stderr
    assert server.lines
    for line in server.lines:
        assert json.loads(line)["jsonrpc"] == "2.0"
    # A clean shutdown writes no envelope (REQ-C-032, #415): what was printed is plain
    # text on stderr
    assert server.json_lines() == [], server.stderr()
    errors = server.stderr()
    assert "warning: THIRD_PARTY_STDOUT" in errors
    assert "echo printed hi" in errors
    assert "setup printed this" in errors
    assert "released proj" in errors  # setup's resource was released as the run ended
    assert TOKEN not in errors


def test_a_handler_or_child_reading_stdin_reads_its_end_not_the_protocol(
    server: Server,
) -> None:
    server.initialize()
    called = _result(server.request("tools/call", {"name": "read-stdin", "arguments": {}}))
    body = called["structuredContent"]
    assert isinstance(body, dict)
    # On failure, the envelope (a child's timeout, say) and the server's stderr say why
    assert body["data"] == {"handler": "", "child": ""}, (body, server.stderr())
    # The client's next request still reaches the server
    assert (
        _result(server.request("tools/call", {"name": "ping", "arguments": {}}))["isError"] is False
    )
    assert server.close() == 0


def test_the_client_closing_stdout_stops_the_server_cleanly(tmp_path: Path, project: Path) -> None:
    read, write = os.pipe()
    os.close(read)  # the client stops reading: the first answer meets a closed pipe
    try:
        started = Server(["--project", str(project)], tmp_path, stdout=write)
    finally:
        os.close(write)
    started.send(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1.0"},
            },
        }
    )
    try:
        code = started.wait()
    except subprocess.TimeoutExpired:
        started.proc.kill()
        started.proc.wait(timeout=WAIT)
        pytest.fail(f"the server did not stop; its stderr:\n{started.stderr()}")
    assert code == 0, started.stderr()
    assert started.json_lines() == [], started.stderr()
    assert "Traceback" not in started.stderr()


def test_closing_stdin_exits_0_with_no_envelope_on_stderr(server: Server) -> None:
    """REQ-C-032's acceptance criterion: the client closing stdin ends the process with
    exit 0 and no envelope on stderr (#415)"""
    server.initialize()
    assert server.close() == 0
    assert server.json_lines() == [], server.stderr()
    assert "released proj" in server.stderr()
    served = [e for e in server.audit_entries() if e["command"] == "mcp.serve"]
    assert [e["exit_code"] for e in served] == [0]


def test_one_audit_entry_per_server_run_with_the_secret_redacted(server: Server) -> None:
    server.initialize()
    server.request("tools/call", {"name": "ping", "arguments": {}})
    assert server.close() == 0
    entries = server.audit_entries()
    served = [e for e in entries if e["command"] == "mcp.serve"]
    assert len(served) == 1
    assert served[0]["exit_code"] == 0
    assert served[0]["args"]["token"] == "[REDACTED]"  # type: ignore[index]
    # Each tool call is an invocation of its command, logged as over treaty-mcp
    assert [e["command"] for e in entries if e["command"] != "mcp.serve"] == ["ping"]
    assert TOKEN not in server.audit.read_text()


def test_a_failure_before_serving_answers_on_stderr_and_writes_nothing_to_stdout(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "nowhere"
    started = Server(["--project", str(missing)], tmp_path, env={"SERVECTL_TOKEN": TOKEN})
    assert started.close() == 80
    assert started.lines == []
    envelope = started.envelope()
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "PROJECT_INVALID"  # type: ignore[index]
    assert TOKEN not in started.stderr()
    assert [e["exit_code"] for e in started.audit_entries()] == [80]


def test_a_bad_startup_flag_exits_2_on_stderr(tmp_path: Path) -> None:
    started = Server(["--no-such-flag"], tmp_path)
    assert started.close() == 2
    assert started.lines == []
    envelope = started.envelope()
    assert envelope["meta"]["exit_code"] == 2  # type: ignore[index]
    assert envelope["meta"]["command"] == "mcp.serve"  # type: ignore[index]


@needs_posix_signals
@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_a_signal_stops_the_server_with_128_plus_n_and_the_envelope_last(
    server: Server, sig: signal.Signals, code: int
) -> None:
    """REQ-C-032: a signal exits 128 + N with the envelope on the last line of stderr
    (#415, reversing #313's exit 0)"""
    server.initialize()
    server.request("tools/list")
    server.proc.send_signal(sig)
    assert server.wait() == code, server.stderr()
    envelope = server.envelope()
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "CANCELLED"  # type: ignore[index]
    assert envelope["error"]["context"]["signal"] == sig.name  # type: ignore[index]
    assert envelope["meta"]["exit_code"] == code  # type: ignore[index]
    for line in server.lines:  # the protocol alone on stdout, the envelope never
        assert json.loads(line)["jsonrpc"] == "2.0"
    served = [e for e in server.audit_entries() if e["command"] == "mcp.serve"]
    assert [e["exit_code"] for e in served] == [code]
    assert "released proj" in server.stderr()


def _answers_in(started: Server, form: str, code: str) -> None:
    """Under ``--format plain`` the run's failure is the plain-text error on stderr, no
    JSON line; in JSON mode it is the envelope on stderr's last line (#461, D-18)"""
    assert started.lines == []  # stdout is the protocol's, in either mode
    if form == "plain":
        assert started.json_lines() == [], started.stderr()
        assert f"servectl: {code}: " in started.stderr()
    else:
        envelope = started.envelope()
        assert envelope["ok"] is False
        assert envelope["error"]["code"] == code  # type: ignore[index]


@pytest.mark.parametrize("form", ["plain", "json"])
def test_a_failure_before_serving_answers_in_the_resolved_format(tmp_path: Path, form: str) -> None:
    missing = tmp_path / "nowhere"
    started = Server(
        ["--project", str(missing), "--format", form], tmp_path, env={"SERVECTL_TOKEN": TOKEN}
    )
    assert started.close() == 80
    _answers_in(started, form, "PROJECT_INVALID")
    assert TOKEN not in started.stderr()


@pytest.mark.parametrize("form", ["plain", "json"])
def test_a_bad_startup_flag_answers_in_the_resolved_format(tmp_path: Path, form: str) -> None:
    started = Server(["--no-such-flag", "--format", form], tmp_path)
    assert started.close() == 2
    _answers_in(started, form, "ARG_ERROR")


@needs_posix_signals
@pytest.mark.parametrize("form", ["plain", "json"])
@pytest.mark.parametrize(("sig", "code"), [(signal.SIGTERM, 143), (signal.SIGINT, 130)])
def test_a_signal_answers_in_the_resolved_format(
    tmp_path: Path, project: Path, form: str, sig: signal.Signals, code: int
) -> None:
    started = Server(
        ["--project", str(project), "--format", form], tmp_path, env={"SERVECTL_TOKEN": TOKEN}
    )
    try:
        started.initialize()
        started.request("tools/list")
        started.proc.send_signal(sig)
        assert started.wait() == code, started.stderr()
    finally:
        if started.proc.poll() is None:
            started.proc.kill()
            started.wait()
    if form == "plain":
        assert started.json_lines() == [], started.stderr()
        assert "servectl: CANCELLED: " in started.stderr()
        for line in started.lines:  # the protocol alone on stdout
            assert json.loads(line)["jsonrpc"] == "2.0"
    else:
        envelope = started.envelope()
        assert envelope["error"]["code"] == "CANCELLED"  # type: ignore[index]
        assert envelope["meta"]["exit_code"] == code  # type: ignore[index]
    assert "released proj" in started.stderr()


def test_a_clean_shutdown_under_plain_writes_no_error(tmp_path: Path, project: Path) -> None:
    started = Server(["--project", str(project), "--format", "plain"], tmp_path)
    started.initialize()
    assert started.close() == 0
    assert started.json_lines() == [], started.stderr()
    assert "servectl: " not in started.stderr()


# In-process


def _servectl() -> App:
    sys.path.insert(0, str(HERE))
    try:
        from fixture_mcp_serve_app import app
    finally:
        sys.path.remove(str(HERE))
    return app


def test_schema_lists_the_startup_flags_with_the_secret_from_env() -> None:
    out = _run(_servectl(), ["mcp", "serve", "--schema"])
    schema = json.loads(out)["data"]
    flags = schema["flags"]
    assert flags["project"]["required"] is True
    assert {"token-from-env", "token-from-file"} <= set(flags)
    assert "token" not in flags  # a secret is never a value on argv
    assert schema["secret_env_vars"] == ["SERVECTL_TOKEN"]


def test_the_manifest_says_stdout_carries_the_protocol() -> None:
    manifest = json.loads(_run(_servectl(), ["manifest"]))["data"]
    entry = manifest["commands"]["mcp.serve"]
    assert "Stdout carries the MCP protocol" in entry["description"]
    assert entry["exit_codes"]["80"]["name"] == "PROJECT_INVALID"


def test_list_tools_prints_the_tools_on_stdout_and_never_serves(project: Path) -> None:
    import io

    out, err = io.StringIO(), io.StringIO()
    code = _servectl().run(
        ["mcp", "serve", "--project", str(project), "--list-tools"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={"SERVECTL_TOKEN": TOKEN},
    )
    assert code == 0
    names = {t["name"] for t in json.loads(out.getvalue())["tools"]}
    assert {"echo", "ping"} <= names
    assert not any(line.startswith("{") for line in err.getvalue().splitlines())


def test_validate_only_still_answers_with_its_envelope_on_stderr(project: Path) -> None:
    """``--validate-only`` never serves, so it is no clean shutdown: its answer stays the
    envelope on the last line of stderr (REQ-O-009, REQ-C-032)"""
    import io

    out, err = io.StringIO(), io.StringIO()
    code = _servectl().run(
        ["mcp", "serve", "--project", str(project), "--validate-only"],
        stdin=io.StringIO(),
        stdout=out,
        stderr=err,
        env={},
    )
    assert code == 0
    assert out.getvalue() == ""
    envelope = json.loads(err.getvalue().strip().splitlines()[-1])
    assert envelope["ok"] is True
    assert envelope["meta"]["validation_only"] is True


def test_a_clean_shutdown_warning_line_has_no_terminal_escapes() -> None:
    """A warning at a clean shutdown is a plain-text stderr line, cleaned as every other
    warning line is: an escape in its message never reaches the terminal raw (#415)"""
    import io

    def setup(args: Startup, ctx: Ctx) -> None:
        ctx.warn("SETUP_NOTE", "title \x1b]0;pwned\x07 clear \x1b[2J done")

    app = App("x", version="1.0.0", mcp=McpServe(args=Startup, setup=setup))
    out, err = io.StringIO(), io.StringIO()
    argv = ["mcp", "serve", "--list-tools"]
    assert app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env={}) == 0
    assert "warning: SETUP_NOTE: title" in err.getvalue()
    assert "\x1b" not in err.getvalue() and "\x07" not in err.getvalue()


@pytest.mark.parametrize(
    ("form", "flags", "env"),
    [
        ("json", ["--format", "yaml"], {}),  # no format resolves: the envelope
        ("json", [], {"SERVECTL_FORMAT": "yaml"}),
        ("json", ["--max-output", "x"], {}),
        ("json", [], {"SERVECTL_MAX_OUTPUT_BYTES": "x"}),
        ("plain", ["--format", "plain", "--max-output", "x"], {}),
        ("plain", ["--max-output", "x"], {"SERVECTL_FORMAT": "plain"}),
        ("json", ["--bogus"], {}),  # an unknown flag before the path (#528)
        ("plain", ["--format", "plain", "--bogus"], {}),
        ("json", ["--max-output", "100", "--bogus"], {}),  # a bad value, then one (#534)
        ("plain", ["--format", "plain", "--max-output", "100", "--bogus"], {}),
        ("json", ["--project", "/tmp"], {}),  # mcp serve's own flag, misplaced
        ("plain", ["--format", "plain", "--project", "/tmp"], {}),
    ],
)
def test_a_bad_global_flag_answers_on_stderr_not_the_protocols_stdout(
    project: Path, form: str, flags: list[str], env: dict[str, str]
) -> None:
    """A global flag refused before the command resolves is still mcp serve's failure:
    stdout stays the protocol's, the ARG_ERROR goes to stderr (#511, D-18)"""
    import io

    out, err = io.StringIO(), io.StringIO()
    argv = [*flags, "mcp", "serve", "--project", str(project)]
    code = _servectl().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env)
    assert code == 2 and out.getvalue() == ""
    if form == "plain":
        assert not any(line.startswith("{") for line in err.getvalue().splitlines())
        assert "servectl: ARG_ERROR: " in err.getvalue()
    else:
        envelope = json.loads(err.getvalue().strip().splitlines()[-1])
        assert envelope["error"]["code"] == "ARG_ERROR"


@pytest.mark.parametrize(
    "argv",
    [
        ["--bogus", "mcp", "--format", "json", "serve"],  # a global's value is no word
        ["--bogus", "mcp", "--max-output", "100", "serve"],
        ["--max-output", "100", "--bogus", "mcp", "--format", "json", "serve"],
    ],
)
def test_a_global_between_the_path_words_after_an_unknown_flag_answers_on_stderr(
    project: Path, argv: list[str]
) -> None:
    """A global flag's value after the unknown flag hides no path word: mcp serve still
    owns stdout (#534)"""
    import io

    out, err = io.StringIO(), io.StringIO()
    full = [*argv, "--project", str(project)]
    code = _servectl().run(full, stdin=io.StringIO(), stdout=out, stderr=err, env={})
    assert code == 2 and out.getvalue() == ""
    assert json.loads(err.getvalue().strip().splitlines()[-1])["error"]["code"] == "ARG_ERROR"


@pytest.mark.parametrize("form", ["json", "plain"])
@pytest.mark.parametrize(
    ("code", "env"),
    [
        ("CONFIG_INVALID", {}),  # a config layer that is no TOML
        ("TRACE_ID_INVALID", {"TOOL_TRACE_ID": "a\x01b"}),
    ],
)
def test_show_configs_error_answers_on_stderr_not_the_protocols_stdout(
    tmp_path: Path, form: str, code: str, env: dict[str, str]
) -> None:
    """--show-config's error under mcp serve is mcp serve's failure: stdout stays the
    protocol's, the error goes to stderr in the resolved format (#527, D-18)"""
    import io

    @dataclass(frozen=True)
    class Region:
        region: str = "eu"

    app = App("servectl", version="1.0.0", settings=Region, mcp=McpServe(args=Startup))
    config = tmp_path / "config.toml"
    config.write_text("x = [[\n", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    argv = ["--format", form, "--show-config", "--config", str(config), "mcp", "serve"]
    exit_code = app.run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env)
    assert exit_code == 2 and out.getvalue() == ""
    if form == "plain":
        assert not any(line.startswith("{") for line in err.getvalue().splitlines())
        assert f"servectl: {code}: " in err.getvalue()
    else:
        envelope = json.loads(err.getvalue().strip().splitlines()[-1])
        assert envelope["error"]["code"] == code


@pytest.mark.parametrize("form", ["json", "plain"])
@pytest.mark.parametrize("flag", ["--schema", "--output-schema"])
def test_a_schemas_bad_audit_log_error_answers_on_stderr_not_the_protocols_stdout(
    form: str, flag: str
) -> None:
    """--schema's error over a bad <APP>_AUDIT_LOG under mcp serve is mcp serve's
    failure: stdout stays the protocol's, the error goes to stderr (#538, D-18)"""
    import io

    out, err = io.StringIO(), io.StringIO()
    argv = ["--format", form, flag, "mcp", "serve"]
    env = {"SERVECTL_AUDIT_LOG": "true"}
    code = _servectl().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env)
    assert code == 2 and out.getvalue() == ""
    if form == "plain":
        assert not any(line.startswith("{") for line in err.getvalue().splitlines())
        assert "servectl: INVALID_AUDIT_LOG_SETTING: " in err.getvalue()
    else:
        envelope = json.loads(err.getvalue().strip().splitlines()[-1])
        assert envelope["error"]["code"] == "INVALID_AUDIT_LOG_SETTING"


@pytest.mark.parametrize("flag", ["--schema", "--output-schema"])
def test_a_schemas_success_under_mcp_serve_stays_on_stdout(flag: str) -> None:
    import io

    out, err = io.StringIO(), io.StringIO()
    argv = ["--format", "json", flag, "mcp", "serve"]
    env = {"SERVECTL_AUDIT_LOG": "0"}
    code = _servectl().run(argv, stdin=io.StringIO(), stdout=out, stderr=err, env=env)
    assert code == 0
    json.loads(out.getvalue())


def test_exec_and_app_call_refuse_it_before_setup_runs(project: Path) -> None:
    envelope = _servectl().call("mcp.serve", {"project": str(project)})
    assert envelope.error is not None
    assert envelope.error.code == "NEEDS_STDIO"
    assert envelope.exit_code == 4


@needs_posix_signals
def test_a_signal_while_the_server_thread_starts_still_stops_it(project: Path) -> None:
    """A SIGTERM landing while ``Thread.start`` waits for the server thread to run, which
    a loaded machine can stretch past the first answers, stops the server like any other
    (#313): exit 143 with the CANCELLED envelope (#415). A trace function raises the signal
    as ``start`` waits; its handler runs at the next bytecode, still inside that wait"""
    import io

    raised: list[threading.Thread] = []

    def trace(frame, event, arg):  # type: ignore[no-untyped-def]
        caller = frame.f_back
        if (
            event == "call"
            and not raised
            and frame.f_code is threading.Event.wait.__code__
            and caller is not None
            and caller.f_code is threading.Thread.start.__code__
            and caller.f_locals["self"].name == "treaty-mcp"
        ):
            raised.append(caller.f_locals["self"])
            signal.raise_signal(signal.SIGTERM)
        return None

    read, write = os.pipe()
    out, err = io.StringIO(), io.StringIO()
    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        with os.fdopen(read, "r", encoding="utf-8") as stdin:
            code = _servectl().run(
                ["mcp", "serve", "--project", str(project)],
                stdin=stdin,
                stdout=out,
                stderr=err,
                env={"SERVECTL_TOKEN": TOKEN},
            )
    finally:
        sys.settrace(previous)
        os.close(write)
    assert raised, "the trace never saw the server thread start"
    envelope = json.loads(err.getvalue().strip().splitlines()[-1])
    assert code == 143, envelope
    assert envelope["error"]["code"] == "CANCELLED"
    assert envelope["error"]["context"]["signal"] == "SIGTERM"
    raised[0].join(timeout=WAIT)
    assert not raised[0].is_alive()


def _run(app: App, argv: list[str]) -> str:
    import io

    out = io.StringIO()
    app.run(argv, stdout=out, stderr=io.StringIO(), env={})
    return out.getvalue()


# Registration


@dataclass(frozen=True, slots=True)
class Startup:
    level: int = Flag(default=1, description="Level")


def test_registration_refuses_what_is_no_mcp_serve() -> None:
    with pytest.raises(RegistrationError, match="args dataclass"):
        McpServe(args=int)
    with pytest.raises(RegistrationError, match="treaty.McpServe"):
        App("x", version="1.0.0", mcp="serve")  # type: ignore[arg-type]
    with pytest.raises(RegistrationError, match="must take"):
        App("x", version="1.0.0", mcp=McpServe(args=Startup, setup=lambda: None))


def test_an_unregistered_exit_code_fails_at_first_use() -> None:
    app = App("x", version="1.0.0", mcp=McpServe(exit_codes=("NOPE",)))
    with pytest.raises(RegistrationError, match="NOPE is not registered"):
        _run(app, ["version"])


def test_no_mcp_serve_without_mcp_serve_declared() -> None:
    app = App("x", version="1.0.0")
    assert all(p.value != "mcp.serve" for p in app.commands)


class Conn:
    @classmethod
    def acquire(cls, args: Startup, ctx: Ctx) -> Conn:
        return cls()


def test_setup_gets_its_resources() -> None:
    def setup(args: Startup, ctx: Ctx, conn: Conn) -> None:
        return None

    app = App("x", version="1.0.0", mcp=McpServe(args=Startup, setup=setup))
    assert app.commands[next(p for p in app.commands if p.value == "mcp.serve")].resources == (
        Conn,
    )
