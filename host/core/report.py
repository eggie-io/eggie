"""Clean, build and post an error report to the Eggie service."""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from host.core import tls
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
    # Cutting at the front can start inside a multi-byte character; drop its stray continuation bytes.
    return text.encode("utf-8")[-limit:].decode("utf-8", "ignore")


def _home_pattern(home: str) -> re.Pattern | None:
    parts = [p for p in re.split(r"[\\/]+", home) if p]
    if not parts:
        return None
    # Any escape depth of the separators; a space may be NBSP or %20.
    word = lambda p: r"(?:[\s\u00a0]|%20)".join(re.escape(w) for w in re.split(r"\s", p))
    drive = re.fullmatch(r"([A-Za-z]):", parts[0])
    if drive:
        first = rf"(?:{drive.group(1)}:|[\\/]+mnt[\\/]+{drive.group(1)})"
    else:
        first = (r"[\\/]+" if home[:1] in "\\/" else "") + word(parts[0])
    joined = r"[\\/]+".join([first] + [word(p) for p in parts[1:]])
    # Below the home, whole segments go (spaces only inside a segment that has a
    # separator after it), but the text after the path, like ": no such file", stays.
    stop = r"\r\n'\"`<>()\[\]"
    seg = rf"[^\s\\/{stop}:]+"
    end = rf"(?![^\s\\/{stop}:])"
    tail = rf"(?P<tail>(?:[\\/]+{seg}(?:[ \u00a0]{seg})*(?=[\\/]))*[\\/]+(?:{seg})?)?"
    return re.compile(joined + end + tail, re.I)


_UNC = re.compile(r"\\\\+[^\s\\/]+[\\/]+[^\s'\"]*")
_KITCHEN = re.compile(r"[\w-]+\.eggie\.app", re.I)


def _clean(text: str, *, home: str, user: str, host: str) -> str:
    # The service refuses NUL; strip it first so it cannot split a name past the scrub.
    text = text.replace("\x00", "")
    pattern = _home_pattern(home)
    if pattern:
        text = pattern.sub(lambda m: "~/<path>" if m["tail"] else "~", text)
    text = _KITCHEN.sub("<kitchen>.eggie.app", text)
    text = scrub(text, home=home, user=user, host=host)
    return _UNC.sub("<path>", text)


def build(screen_text: str, log_text: str, *, home: str, user: str, host: str) -> str:
    screen = _clean(screen_text, home=home, user=user, host=host)
    log = _clean(log_text, home=home, user=user, host=host)
    if not log.strip():
        return _tail_bytes(screen, MAX_LOG_BYTES)
    budget = MAX_LOG_BYTES - len((screen + _LOG_HEADER).encode("utf-8"))
    if budget <= 0:
        return _tail_bytes(screen, MAX_LOG_BYTES)
    return screen + _LOG_HEADER + _tail_bytes(log, budget)


def _http_post(url: str, data: bytes) -> bytes:
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "Eggie-Desktop"})
    with urllib.request.urlopen(req, timeout=SEND_TIMEOUT, context=tls.context()) as resp:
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
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        raise ReportNotSent("offline") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise ReportNotSent("refused") from exc
