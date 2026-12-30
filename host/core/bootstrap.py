from __future__ import annotations

import base64
import os
import re

from host.core import constants


class BootstrapError(RuntimeError):
    """A command run inside the guest failed; carries the guest's own output."""

    def __init__(self, message: str, code: str = "bootstrap_failed"):
        super().__init__(message)
        self.code = code


# Downloaded in full before it runs: `curl | bash` executes whatever arrived
# before a dropped connection. python3 covers a rootfs that ships without curl.
# 75 is constants.BOOTSTRAP_NETWORK_EXIT; 22, curl's code for an HTTP error,
# means the site answered, so nothing is blocked.
_STUB = """set -euo pipefail
fetch() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$1"
  else
    python3 -c 'import sys, urllib.error, urllib.request
try:
    sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=60).read().decode())
except urllib.error.HTTPError as e:
    print(e, file=sys.stderr)
    sys.exit(22)' "$1"
  fi
}
script="$(fetch "$1")" || {
  rc=$?
  echo "could not download the Eggie installer from $1" >&2
  if [ "$rc" = 22 ]; then exit 1; fi
  exit 75
}
EGGIE_RUNTIME_URL="$1" bash -c "$script"
"""
_STUB_PATH = "/tmp/eggie-bootstrap.sh"

# The command reaches the guest as one `bash -lc` argument through wsl.exe or
# ssh, where a space or quote would be parsed again.
_SHELL_SAFE = re.compile(r"[A-Za-z0-9._:/@+=-]+")

# CSI (colours, cursor moves) and OSC sequences. The installer's npx/apt
# output is written for a terminal; the wizard shows it in a <pre>.
_TERMINAL_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def _shell_safe(value: str, name: str) -> str:
    if not _SHELL_SAFE.fullmatch(value):
        raise BootstrapError(
            f"{name} contains characters the VM command line cannot carry: {value!r}",
            "bootstrap_bad_source")
    return value


def _run(provider, argv, *, step: str):
    result = provider.exec(argv, root=True)
    if not result.ok:
        detail = _TERMINAL_ESCAPE.sub("", result.stderr or result.stdout).strip()
        raise BootstrapError(
            f"{step} failed inside the VM (exit {result.returncode})"
            + (f":\n{detail}" if detail else "."),
            "bootstrap_no_network" if result.returncode == constants.BOOTSTRAP_NETWORK_EXIT
            else "bootstrap_failed")
    return result


def _installed(provider) -> bool:
    return provider.exec(["test", "-s", constants.RUNTIME_MARKER], root=True).ok


def _entrypoint(ref: str) -> str:
    # dev's get.sh is tried with dev's runtime, before main serves it to everyone.
    if ref == constants.DEV_BRANCH:
        return constants.RUNTIME_URL.replace("/main/", f"/{constants.DEV_BRANCH}/")
    return constants.RUNTIME_URL


def bootstrap(provider, *, source: str | None = None, repair: bool = False,
              update: bool = False, ref: str = "", by_app: bool = False) -> None:
    """Install the runtime in the VM unless it is already there.

    `repair` reinstalls regardless and tells the installer to keep the ref it
    has and recreate the api container. `update` moves to the newest release
    speaking an API this host supports, leaving an up-to-date VM untouched.
    `ref` names a branch instead, `by_app` says this app chose it. A ref in the
    environment beats both.
    """
    installed = _installed(provider)
    if installed and not repair and not update:
        return
    named = os.environ.get("EGGIE_RUNTIME_REF", "")
    if named:
        ref, by_app = named, False
    elif not installed and constants.APP_RUNTIME_REF:
        ref, by_app = constants.APP_RUNTIME_REF, True
    url = _shell_safe(
        source or os.environ.get("EGGIE_RUNTIME_URL") or _entrypoint("" if named else ref),
        "EGGIE_RUNTIME_URL")
    apis = ",".join(str(n) for n in sorted(constants.SUPPORTED_API))
    assignments = [f"EGGIE_RUNTIME_API={apis}"]
    if ref:
        assignments.append(f"EGGIE_RUNTIME_REF={_shell_safe(ref, 'EGGIE_RUNTIME_REF')}")
    if by_app:
        assignments.append("EGGIE_RUNTIME_BY_APP=1")
    if repair:
        assignments.append("EGGIE_RUNTIME_REPAIR=1")
    if update:
        assignments.append("EGGIE_RUNTIME_UPDATE=1")
    encoded = base64.b64encode(_STUB.encode()).decode("ascii")
    command = " ".join([*assignments, "bash", _STUB_PATH, url])
    _run(provider,
         ["bash", "-lc", f"echo {encoded} | base64 -d > {_STUB_PATH} && {command}"],
         step="installing Eggie inside the VM")
    # The installer writes the marker last, so its absence means it stopped
    # early without a non-zero status reaching us.
    if not _installed(provider):
        raise BootstrapError(
            "the Eggie installer reported success but left no "
            f"{constants.RUNTIME_MARKER}", "bootstrap_incomplete")
