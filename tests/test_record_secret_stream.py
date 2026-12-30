"""A streamed child's lines are redacted of every ``stdin_records=`` record's secret
fields at a cost that does not grow with how many the run has learned (#576)"""

import io
import json
import sys
import time
from dataclasses import dataclass

from treaty import App, Ctx, NoArgs
from treaty._redact import LearnedSecrets, StreamRedactor
from treaty._subprocess import LINE_BYTES

EVERY = 50
"""A handler runs one streamed child every this many records"""
CHILD = [sys.executable, "-c", "print('\\n'.join('line %d of the child' % n for n in range(200)))"]


@dataclass(frozen=True, slots=True)
class Login:
    user: str
    api_token: str


def login_app() -> App:
    app = App("logins", version="1.0.0")

    @app.command("follow", description="Stream a child per login", danger_level="safe",
                 exit_codes=(), stdin_records=Login)  # fmt: skip
    def follow(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        n = 0
        for _ in ctx.stdin_records:
            if n % EVERY == 0:
                ctx.run(CHILD, stream=True)
            n += 1
        return {"count": n}

    @app.command("split", description="Stream a login's token past the line split",
                 danger_level="safe", exit_codes=(), stdin_records=Login)  # fmt: skip
    def split(args: NoArgs, ctx: Ctx) -> dict[str, int]:
        # The 64 KiB split falls inside the token: its halves arrive as two chunks
        write = "import sys; sys.stdout.write('a' * int(sys.argv[1]) + sys.argv[2] + '\\n')"
        for record in ctx.stdin_records:
            argv = [sys.executable, "-c", write, str(LINE_BYTES - 5), record.api_token]
            ctx.run(argv, stream=True)
        return {}

    return app


def run(command: str, logins: list[dict[str, str]]) -> str:
    err = io.StringIO()
    code = login_app().run(
        [command, "--format", "json", "-v"],
        stdin=io.StringIO("".join(json.dumps(login) + "\n" for login in logins)),
        stdout=io.StringIO(),
        stderr=err,
        env={},
        isatty=False,
    )
    assert code == 0, err.getvalue()
    return err.getvalue()


def logged(text: str) -> list[str]:
    return [json.loads(line)["message"] for line in text.splitlines()]


def _seconds(records: int) -> float:
    """The faster of two runs of ``follow`` over ``records`` logins, each its own token, new
    to each run, so no run reuses what an earlier one compiled"""
    best = float("inf")
    for attempt in range(2):
        logins = [
            {"user": f"u{n}", "api_token": f"tok-{attempt}-{n:08d}-{'x' * 20}"}
            for n in range(records)
        ]
        started = time.perf_counter()
        run("follow", logins)
        best = min(best, time.perf_counter() - started)
    return best


def test_streaming_a_child_per_records_stays_near_linear() -> None:
    # Each child's redaction must not cost more as more records' secrets are known. Linear
    # is a ratio near 8 (10 children against 80), quadratic near 64
    small, large = _seconds(500), _seconds(4000)
    assert large / small < 24, f"500 records {small:.3f}s, 4000 records {large:.3f}s"


def test_a_records_secret_cut_by_the_line_split_is_redacted_whole() -> None:
    token = "tok-9f8e7d6c5b4a"
    text = run("split", [{"user": "ann", "api_token": token}])
    assert token[:5] not in text and token[5:] not in text
    assert "".join(logged(text)) == "a" * (LINE_BYTES - 5) + "[REDACTED]"


def test_a_secret_learned_mid_stream_is_held_back_and_replaced_whole() -> None:
    learned = LearnedSecrets()
    redactor = StreamRedactor({"pin-1234"}, learned)
    assert redactor.feed("one ", ended=False) is None  # within pin-1234's hold-back
    # Learned on another thread before the token arrives: held back by its length, not
    # only by the longest secret known when the stream started
    learned.update({"tok-9f8e7d6c5b4a"})
    assert redactor.feed("tok-9f8e7d", ended=False) is None
    shown = redactor.feed("6c5b4a two pin-1234\n", ended=True)
    assert shown == "one [REDACTED] two [REDACTED]\n"


def test_overlapping_secrets_in_a_stream_are_replaced_as_one() -> None:
    learned = LearnedSecrets()
    learned.update({"aaaab"})
    redactor = StreamRedactor({"aaabcccccccc"}, learned)
    assert redactor.feed("x aaaabccc", ended=False) is None
    assert redactor.feed("ccccc y\n", ended=True) == "x [REDACTED] y\n"
