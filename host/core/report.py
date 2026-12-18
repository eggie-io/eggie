"""Clean, build and post an error report to the Eggie service."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from host.core.events import scrub

MAX_LOG_BYTES = 49152
LOG_LINES = 200
SEND_TIMEOUT = 10.0
_LOG_HEADER = "\n\n--- eggie.log (last lines) ---\n"


class ReportNotSent(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def log_tail(path: Path | None, lines: int = LOG_LINES) -> str:
    if path is None:
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _tail_bytes(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    # A cut inside a multi-byte character leaves a stray lead byte; drop it.
    return text.encode("utf-8")[-limit:].decode("utf-8", "ignore")


def build(screen_text: str, log_text: str, *, home: str, user: str, host: str) -> str:
    # The service refuses NUL; strip it first so it cannot split a name past the scrub.
    screen = scrub(screen_text.replace("\x00", ""), home=home, user=user, host=host)
    log = scrub(log_text.replace("\x00", ""), home=home, user=user, host=host)
    if not log.strip():
        return _tail_bytes(screen, MAX_LOG_BYTES)
    budget = MAX_LOG_BYTES - len((screen + _LOG_HEADER).encode("utf-8"))
    if budget <= 0:
        return _tail_bytes(screen, MAX_LOG_BYTES)
    return screen + _LOG_HEADER + _tail_bytes(log, budget)


def _http_post(url: str, data: bytes) -> bytes:
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "Eggie-Desktop"})
    with urllib.request.urlopen(req, timeout=SEND_TIMEOUT) as resp:
        return resp.read()


def send(base: str | None, body: dict, *,
         post: Callable[[str, bytes], bytes] | None = None) -> str:
    if base is None:
        raise ReportNotSent("not_set_up")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    try:
        answer = (post or _http_post)(f"{base}/v1/desktop-reports", data)
        return str(json.loads(answer)["number"])
    except urllib.error.HTTPError as exc:
        raise ReportNotSent("too_many" if exc.code == 429 else "refused") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ReportNotSent("offline") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise ReportNotSent("refused") from exc
