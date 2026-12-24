"""Credentials a library writes in the text of its own log records (REQ-F-051): treaty never
had their values as secrets, so it knows them by the names they are written under"""

import io
import json
import logging
import time

import pytest

from treaty import App, Ctx, NoArgs
from treaty._app import _Records
from treaty._redact import mask_credentials

LEAK = "s3cr3t.V4lue"
MASK = "[REDACTED]"


class _Alone(_Records):
    """The root handler as outside pytest, whose own handlers would take the record"""

    def _handled_elsewhere(self, record: logging.LogRecord) -> bool:
        return False


HIDDEN = {
    "a quoted value": (f"crumb = '{LEAK}'", "crumb = '[REDACTED]'"),
    "a bare value": (f"access_token={LEAK} expires=60", "access_token=[REDACTED] expires=60"),
    "a value with a quote": (f"password='x\\'{LEAK}' ok", "password='[REDACTED]' ok"),
    "a value without its end": (f"password='{LEAK} more", "password='[REDACTED]"),
    "a cookie header": (f"Cookie: A3={LEAK}; B={LEAK}\nnext", "Cookie: [REDACTED]\nnext"),
    "an authorization header": (f"Authorization: Basic {LEAK}", "Authorization: [REDACTED]"),
    "a JSON body": (f'{{"api_key": "{LEAK}", "n": 1}}', '{"api_key": "[REDACTED]", "n": 1}'),
    "escaped JSON": (f'{{\\"token\\": \\"{LEAK}\\"}}', '{\\"token\\": \\"[REDACTED]\\"}'),
    "a dict of bytes": (f"{{b'Cookie': b'{LEAK}'}}", "{b'Cookie': b'[REDACTED]'}"),
    "header pairs": (
        f"[(b'Set-Cookie', b'A3={LEAK}; Path=/'), (b'Age', b'0')]",
        "[(b'Set-Cookie', b'[REDACTED]'), (b'Age', b'0')]",
    ),
    "a cookie jar": (f"<Cookie A3={LEAK} for .x.com/>", "<Cookie A3=[REDACTED] for .x.com/>"),
    "a mapping of cookies": (f"cookies={{'A3': '{LEAK}'}}", "cookies=[REDACTED]"),
    "a query": (
        f'"GET /q?crumb={LEAK}&symbols=A HTTP/1.1" 200',
        '"GET /q?crumb=[REDACTED]&symbols=A HTTP/1.1" 200',
    ),
    "a query in a quoted URL": (
        f"url='https://x/?token={LEAK}'",
        "url='https://x/?token=[REDACTED]'",
    ),
    "a password in a URL": (
        f"proxy http://me:{LEAK}@host:80",
        f"proxy http://me:{MASK}@host:80",
    ),
    "a password with an @ in a URL": (
        f"proxy http://me:p@{LEAK}@host?to=a@b",
        f"proxy http://me:{MASK}@host?to=a@b",
    ),
    "a bearer token": (f"sent Bearer {LEAK}", "sent Bearer [REDACTED]"),
}

KEPT = (
    "reusing cookie",
    "toggling cookie strategy basic -> csrf",
    "token_count=12 max_tokens=4096 author=me public_key=abc",
    "breadcrumb = 'home'",
    "cache key = 42",
    "api_key=None password='' token=",
    "if token == expected",
    "Starting new HTTPS connection (1): example.com:443",
    "Bearer authentication is off",
)


@pytest.mark.parametrize(("text", "shown"), HIDDEN.values(), ids=HIDDEN.keys())
def test_a_credential_written_under_its_name_is_masked(text: str, shown: str) -> None:
    assert mask_credentials(text) == shown
    assert mask_credentials(shown) == shown


@pytest.mark.parametrize("text", KEPT)
def test_text_without_a_credential_stays_readable(text: str) -> None:
    assert mask_credentials(text) == text


@pytest.mark.parametrize(
    "piece", ["a", "a=", "token=", "token='", "://a:", "Bearer ", "\\", "<Cookie "]
)
def test_a_long_message_is_read_in_linear_time(piece: str) -> None:
    started = time.perf_counter()
    mask_credentials(piece * 40_000)
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("mode", ["json", "plain"])
@pytest.mark.parametrize("level", [logging.DEBUG, logging.ERROR])
def test_a_library_record_never_shows_a_credential(level: int, mode: str) -> None:
    app = App("logctl", version="1.0.0")

    @app.command("fetch", description="Fetch", danger_level="safe", exit_codes=())
    def fetch(args: NoArgs, ctx: Ctx) -> dict[str, str]:
        logging.getLogger("lib").log(level, "crumb = '%s'", LEAK)
        return {"status": "ok"}

    err = io.StringIO()
    app.run(["fetch", "--debug", "--format", mode], stdout=io.StringIO(), stderr=err, env={})
    assert LEAK not in err.getvalue()
    assert "crumb = '[REDACTED]'" in err.getvalue()
    if mode == "json":
        assert all(json.loads(line) for line in err.getvalue().splitlines())


def test_a_record_written_as_last_resort_never_shows_a_credential(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A handler thread that outlived its run logs with no run attached"""
    try:
        raise ConnectionError(f"proxy http://me:{LEAK}@host refused")
    except ConnectionError as exc:
        failure = (type(exc), exc, exc.__traceback__)
    record = logging.LogRecord(
        "lib", logging.ERROR, __file__, 1, f"Cookie: A3={LEAK}", None, failure
    )
    _Alone().emit(record)
    err = capsys.readouterr().err
    assert LEAK not in err
    assert "Cookie: [REDACTED]" in err and f"http://me:{MASK}@host" in err
