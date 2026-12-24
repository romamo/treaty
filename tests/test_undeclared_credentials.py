"""Credentials nobody declared, in what a library prints and in the text of an exception no
handler caught (REQ-F-051): known by the names they are written under, as in its log records"""

import io
import json
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest

from treaty import App, Ctx, NoArgs
from treaty._redact import mask_credentials

LEAK = "s3cr3t.V4lue"
MASK = "[REDACTED]"


class InvalidToken(Exception):
    """An exception whose own name reads as a credential's"""


def _raise(exc: BaseException) -> None:
    raise exc


def _chained() -> None:
    try:
        raise ConnectionError(f"proxy http://me:{LEAK}@host refused")
    except ConnectionError as exc:
        raise RuntimeError("no quotes") from exc


def _noted() -> None:
    exc = RuntimeError("no quotes")
    exc.add_note(f"Cookie: A3={LEAK}")
    raise exc


def _grouped() -> None:
    raise ExceptionGroup("batch", [ValueError(f"crumb = '{LEAK}'"), InvalidToken("expired now")])


def app_of(work: Callable[[], object]) -> App:
    app = App("leakctl", version="1.0.0")

    @app.command("go", description="Go", danger_level="safe", exit_codes=())
    def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        work()
        return {"status": "ok"}

    @app.command(
        "tool", description="Delegate", danger_level="safe", exit_codes=(), passthrough=True
    )
    def tool(args: NoArgs, ctx: Ctx) -> int:
        work()
        return 0

    return app


def run(work: Callable[[], object], *flags: str) -> tuple[dict, str, str]:
    out, err = io.StringIO(), io.StringIO()
    app_of(work).run(["go", *flags], stdout=out, stderr=err, env={}, isatty=False)
    return json.loads(out.getvalue()), out.getvalue(), err.getvalue()


@pytest.mark.parametrize("flag", ["--verbose", "--debug"])
@pytest.mark.parametrize(
    "work",
    [
        lambda: print(f"Cookie: A3={LEAK}; B={LEAK}"),
        lambda: print(f"crumb = '{LEAK}'", end=""),
        lambda: (sys.stdout.write("Bearer s3cr3"), sys.stdout.write("t.V4lue\n")),
        lambda: print(json.dumps({"api_key": LEAK})),
    ],
    ids=["a header", "a line without its end", "two writes", "a line of JSON"],
)
def test_printed_text_never_shows_a_credential(work: Callable[[], object], flag: str) -> None:
    _, out, err = run(work, flag)
    assert LEAK not in out + err and "t.V4lue" not in out + err
    assert MASK in err


def test_the_stdout_warning_never_shows_a_credential() -> None:
    envelope, out, _ = run(lambda: print(f"GET /q?crumb={LEAK}&symbols=A"))
    assert LEAK not in out
    [warning] = envelope["warnings"]
    assert warning["code"] == "THIRD_PARTY_STDOUT"
    assert warning["context"]["text"] == f"GET /q?crumb={MASK}&symbols=A"


def test_a_delegated_tools_output_is_passed_on_as_written() -> None:
    out, err = io.StringIO(), io.StringIO()
    app = app_of(lambda: print(f"token={LEAK}"))
    app.run(["tool"], stdout=out, stderr=err, env={}, isatty=False)
    assert out.getvalue() == f"token={LEAK}\n"


@pytest.mark.parametrize("flags", [(), ("--debug",)], ids=["plainly", "under --debug"])
@pytest.mark.parametrize(
    "work",
    [
        lambda: _raise(RuntimeError(f"GET /q?crumb={LEAK} failed")),
        lambda: _raise(RuntimeError(f"sent\nCookie: A3={LEAK}\nand failed")),
        _chained,
        _noted,
        _grouped,
        lambda: _raise(SystemExit(f"token={LEAK}")),
    ],
    ids=["its message", "a line of it", "its cause", "its note", "its group", "sys.exit"],
)
def test_a_crash_never_shows_a_credential(
    work: Callable[[], object], flags: tuple[str, ...]
) -> None:
    envelope, out, err = run(work, *flags)
    assert envelope["ok"] is False
    assert LEAK not in out + err
    assert MASK in err


def test_a_crash_stays_readable() -> None:
    """An exception's own name is no credential's, and neither is a line of its source"""

    def work() -> None:
        api_key = str(len("abc"))
        raise InvalidToken("signature expired " + api_key)

    envelope, _, err = run(work)
    assert envelope["error"]["message"].endswith("raised InvalidToken: signature expired 3")
    assert "InvalidToken: signature expired 3" in err
    assert 'raise InvalidToken("signature expired " + api_key)' in err
    _, _, err = run(_grouped)
    assert "InvalidToken: expired now" in err


def in_a_process(tmp_path: Path, script: str) -> tuple[str, str]:
    path = tmp_path / "leak.py"
    path.write_text(textwrap.dedent(script), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(path), "go"], capture_output=True, text=True, check=False
    )
    assert "Traceback" not in done.stderr, done.stderr
    return done.stdout, done.stderr


def test_descriptor_1_never_shows_a_credential(tmp_path: Path) -> None:
    out, err = in_a_process(
        tmp_path,
        f"""
        import os
        from treaty import App, Ctx, NoArgs

        app = App("leakctl", version="1.0.0")

        @app.command("go", description="Go", danger_level="safe", exit_codes=())
        def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
            os.write(1, b"Set-Cookie: A3={LEAK}\\n")
            return {{"status": "ok"}}

        app.main()
        """,
    )
    assert LEAK not in out + err
    [warning] = json.loads(out)["warnings"]
    assert warning["context"]["text"] == f"Set-Cookie: {MASK}"
    assert f"Set-Cookie: {MASK}" in err


def test_a_call_leaves_what_its_handler_prints_to_the_host(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``App.call`` keeps a print on the host's own stdout: output, not diagnostics"""
    app_of(lambda: print("next_token=page2")).call("go", {})
    assert capsys.readouterr().out == "next_token=page2\n"


def test_a_print_after_the_timeout_never_shows_a_credential(tmp_path: Path) -> None:
    """In a process of its own: another test's late thread would keep the streams"""
    out, err = in_a_process(
        tmp_path,
        f"""
        import io, threading
        from treaty import App, Ctx, NoArgs

        app = App("leakctl", version="1.0.0", default_timeout=0.1)
        over, workers = threading.Event(), []

        @app.command("go", description="Go", danger_level="safe", exit_codes=())
        def go(args: NoArgs, ctx: Ctx) -> dict[str, str]:
            workers.append(threading.current_thread())
            over.wait(30)
            print("token={LEAK}")
            return {{"status": "ok"}}

        app.run(["go"], stdout=io.StringIO(), stderr=io.StringIO(), env={{}}, isatty=False)
        over.set()
        workers[0].join(30)
        """,
    )
    assert out == "" and err == f"token={MASK}\n"


def test_the_rest_of_a_value_a_long_line_split_is_masked() -> None:
    assert mask_credentials(f"token={MASK}t.V4lue&n=1") == f"token={MASK}&n=1"
