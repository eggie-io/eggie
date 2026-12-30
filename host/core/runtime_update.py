from __future__ import annotations

import base64
import json
import logging
import os
import re

from . import constants

log = logging.getLogger(__name__)

_RELEASE = re.compile(r"runtime-v\d+\.\d+\.\d+")


def is_release(ref: str) -> bool:
    return _RELEASE.fullmatch(ref) is not None


def move_for(installed: str, by_app: str) -> str | None:
    """Where this app takes a VM: a branch, "" for the newest release, or None
    to leave it. `by_app` is the branch an app put the VM on, if one did."""
    if not installed or os.environ.get("EGGIE_RUNTIME_REF"):
        return None
    if constants.APP_RUNTIME_REF:
        return constants.APP_RUNTIME_REF if is_release(installed) else None
    return "" if installed == by_app else None


def _read(provider, path: str) -> str:
    result = provider.exec(["cat", path])
    return result.stdout.strip() if result.ok else ""


def installed_ref(provider) -> str:
    return _read(provider, constants.RUNTIME_MARKER)


def branch_by_app(provider, installed: str) -> str:
    """Asked only off the releases: a public user's VM never pays for it."""
    return "" if not installed or is_release(installed) else _read(provider, constants.RUNTIME_BY_APP)


def follow_app(provider) -> None:
    """Move the VM to the runtime this app brings. A failure is not the app's:
    the VM keeps the runtime it had and the next launch tries again."""
    from .bootstrap import bootstrap

    try:
        installed = installed_ref(provider)
        ref = move_for(installed, branch_by_app(provider, installed))
        if ref is None:
            return
        log.info("moving the VM from %s to %s", installed, ref or "the newest release")
        bootstrap(provider, update=True, ref=ref, by_app=bool(ref))
    except Exception as e:
        log.warning("could not move the VM to the runtime this app brings: %s", e)


def declare_supported(provider) -> bool:
    """Tell the VM which API numbers this host speaks."""
    body = json.dumps({"supported_api": sorted(constants.SUPPORTED_API)})
    encoded = base64.b64encode(body.encode()).decode("ascii")
    # Through a temp file: the boot unit may read it at any moment.
    tmp = f"{constants.HOST_JSON}.tmp"
    result = provider.exec(
        ["bash", "-lc", f"echo {encoded} | base64 -d > {tmp} && mv {tmp} {constants.HOST_JSON}"],
        root=True)
    return result.ok
