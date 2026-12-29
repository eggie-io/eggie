"""Whether this computer can find a project's usual address, and how to reach
a project when it cannot."""
from __future__ import annotations

import socket
from collections.abc import Callable
from urllib.parse import urlsplit
from urllib.request import Request


def loopback_request(url: str) -> Request:
    """`url` asked of this computer directly, with no DNS lookup of its name."""
    parts = urlsplit(url)
    port = f":{parts.port}" if parts.port else ""
    return Request(f"http://127.0.0.1{port}{parts.path or '/'}",
                   headers={"Host": parts.netloc})


def problem(domain: str, *, lookup: Callable[[str], str] | None = None) -> str:
    """Empty when names under `domain` lead to this computer, else what
    happened. Some routers refuse such names, others answer 0.0.0.0."""
    try:
        found = (lookup or socket.gethostbyname)(f"eggie-check.{domain}")
    except OSError as e:
        return f"{type(e).__name__}: {e}"
    return "" if found == "127.0.0.1" else f"answered {found}"
