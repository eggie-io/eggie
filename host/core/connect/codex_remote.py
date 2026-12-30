"""Codex on a kitchen: install it, then sign in through the browser here."""

from __future__ import annotations

import logging
import queue
import re
import socket
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass

from ..provider import Completed
from . import ssh
from .ssh import Probe

log = logging.getLogger(__name__)

CALLBACK_PORT = 1455
# The instance's runtime says how Codex installs there, so a change to it needs no host release.
READ_SETUP = ("python3 -c 'import json;print(json.load(open("
              "\"/opt/eggie/runtime/agents/codex/agent.json\"))[\"setup\"][\"run\"])'")

_URL = re.compile(r"https://\S+")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_SIGN_IN_ORIGIN = ("https", "auth.openai.com")
# How often a wait looks at `cancelled`.
_TICK = 0.5
CANCELLED = "Cancelled"


@dataclass(frozen=True)
class Host:
    """Where Codex runs: a login-shell script runner, and the argv of a
    `codex login` whose callback port reaches this computer's 1455."""
    shell: Callable[[str], Completed]
    login: list[str]
    # Ends a `codex login` its killed process left running; ssh's hang-up does that itself.
    stop: str = ""


# [c]: the pattern matches codex login, never the shell that runs pkill.
STOP_LOGIN = "pkill -f '[c]odex login' || true"


def over_ssh(run, alias: str) -> Host:
    return Host(lambda script: ssh.login_shell(run, alias, script),
                ["ssh", "-T", "-o", "ExitOnForwardFailure=yes",
                 "-L", f"{CALLBACK_PORT}:127.0.0.1:{CALLBACK_PORT}",
                 alias, "bash -lc 'codex login'"])


def ensure_installed(host: Host) -> Probe:
    if host.shell("command -v codex").ok:
        return Probe(True, "")
    read = host.shell(READ_SETUP)
    # The last line: a login shell's profile may print above it.
    setup = read.stdout.strip().splitlines()[-1:] if read.ok else []
    if not setup:
        return Probe(False, "This Eggie can't install Codex; update Eggie and try again.")
    installed = host.shell(setup[0])
    if not installed.ok:
        lines = (installed.stderr or installed.stdout).splitlines()
        return Probe(False, lines[-1] if lines else f"install exited {installed.returncode}")
    if host.shell("command -v codex").ok:
        return Probe(True, "")
    return Probe(False, "Codex was installed but is not on the PATH")


def signed_in(host: Host) -> bool:
    return host.shell("codex login status").ok


def sandbox_works(host: Host) -> Probe:
    # Only bwrap's own complaint fails it: a Codex whose CLI has changed proves nothing.
    result = host.shell("codex sandbox -- true")
    if result.ok:
        return Probe(True, "")
    lines = [line for line in (result.stderr + "\n" + result.stdout).splitlines()
             if line.startswith("bwrap:")]
    return Probe(False, lines[-1]) if lines else Probe(True, "")


def _popen(argv):
    # The Windows app has no console, so a console program would open its own window.
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding="utf-8", errors="replace", bufsize=1,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def sign_in(host: Host, *, popen=_popen, open_url=webbrowser.open,
            port_free=_port_free, timeout: float = 600,
            url_timeout: float = 60, cancelled=lambda: False) -> Probe:
    if not port_free(CALLBACK_PORT):
        return Probe(False, f"Port {CALLBACK_PORT} on this computer is in use; "
                            "close what uses it (often another Codex sign-in) "
                            "and run this again.")
    try:
        proc = popen(host.login)
    except OSError as e:
        return Probe(False, str(e))
    try:
        return _await_login(proc, open_url, timeout, url_timeout, cancelled)
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if host.stop:
                try:
                    host.shell(host.stop)
                except Exception as e:
                    log.warning("could not stop codex login: %s", e)


def _wait(proc, deadline: float, cancelled) -> int | None:
    """The exit code, or None once `cancelled` says so; TimeoutExpired at the deadline."""
    while not cancelled():
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired("ssh", 0)
        try:
            return proc.wait(timeout=min(left, _TICK))
        except subprocess.TimeoutExpired:
            continue
    return None


def _await_login(proc, open_url, timeout: float, url_timeout: float, cancelled) -> Probe:
    lines: queue.Queue = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()

    start = time.monotonic()
    deadline = start + max(timeout, 1)
    last = ""
    url = None
    while url is None:
        if cancelled():
            return Probe(False, CANCELLED)
        left = url_timeout - (time.monotonic() - start)
        if left <= 0:
            return Probe(False, last or "No sign-in link appeared")
        try:
            line = lines.get(timeout=min(left, _TICK))
        except queue.Empty:
            continue
        if line is None:
            break
        line = _ANSI.sub("", line)
        # wsl.exe's own messages are UTF-16, read here as UTF-8: a NUL after every
        # letter. Only for `last`: a link in one must not pass for the sign-in link.
        last = line.replace("\x00", "").strip() or last
        found = _URL.search(line)
        if found:
            url = found.group(0).rstrip(".,)")
    try:
        if url is None:
            code = _wait(proc, deadline, cancelled)
            return Probe(False, CANCELLED if code is None else last or f"codex login exited {code}")
        if urllib.parse.urlsplit(url)[:2] != _SIGN_IN_ORIGIN:
            return Probe(False, "Codex printed an unexpected sign-in address; nothing was opened.")
        open_url(url)
        code = _wait(proc, deadline, cancelled)
    except subprocess.TimeoutExpired:
        return Probe(False, "Sign-in was not finished in time")
    if code is None:
        return Probe(False, CANCELLED)
    return Probe(True, "") if code == 0 else Probe(False, last or f"codex login exited {code}")
