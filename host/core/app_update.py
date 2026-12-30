"""Is there a newer desktop app, and where is its installer?"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from . import constants

RELEASES_URL = constants.HOST_RELEASES_URL
_TAG = re.compile(r"app-v(\d+\.\d+\.\d+(?:-rc\.\d+)?)")
_SUMS = "SHA256SUMS"
# Set to 1 on a test machine: a public app there is offered candidates too.
CANDIDATES_ENV = "EGGIE_APP_CANDIDATES"


@dataclass(frozen=True)
class AppRelease:
    version: str
    url: str
    sha256: str


def parse_version(text: str) -> tuple[int, int, int, int, int] | None:
    """Sorts as releases do: 0.3.6-rc.1 < 0.3.6-rc.2 < 0.3.6 < 0.3.7-rc.1."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.(\d+))?", text)
    if not match:
        return None
    major, minor, patch = (int(n) for n in match.groups()[:3])
    if match[4] is None:
        return major, minor, patch, 1, 0
    return major, minor, patch, 0, int(match[4])


def is_candidate(version: str) -> bool:
    parsed = parse_version(version)
    return parsed is not None and parsed[3] == 0


def pick_release(releases, *, current: str, asset_name: Callable[[str], str],
                 candidates: bool | None = None):
    """The newest release above `current` this machine can install.

    A public app is offered public releases only. A candidate (or any app
    with `candidates` on) is offered newer candidates and public releases
    alike, so a test machine follows rc.1 -> rc.2 -> the release by itself.
    """
    floor = parse_version(current) or (0, 0, 0, 0, 0)
    if candidates is None:
        candidates = is_candidate(current)
    found = []
    for release in releases:
        if release.get("draft"):
            continue
        tag = _TAG.fullmatch(release.get("tag_name", ""))
        if not tag or parse_version(tag[1]) <= floor:
            continue
        if is_candidate(tag[1]):
            if not candidates:
                continue
        elif release.get("prerelease"):
            # A public number marked pre-release is being held back from everyone.
            continue
        assets = {a.get("name"): a for a in release.get("assets", [])}
        installer, sums = assets.get(asset_name(tag[1])), assets.get(_SUMS)
        if installer and sums:
            found.append((parse_version(tag[1]), tag[1], installer, sums))
    if not found:
        return None
    _, version, installer, sums = max(found, key=lambda f: f[0])
    return version, installer, sums


def _digest_for(sums: str, name: str) -> str | None:
    for line in sums.splitlines():
        parts = line.split()
        # sha256sum marks binary mode with a leading "*" on the name.
        if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            return parts[0]
    return None


def _fetch(url: str) -> bytes:
    from urllib.request import Request, urlopen
    from . import tls
    # GitHub's API refuses requests without a User-Agent.
    request = Request(url, headers={"User-Agent": f"eggie/{constants.APP_FULL_VERSION}",
                                    "Accept": "application/vnd.github+json"})
    with urlopen(request, timeout=10, context=tls.context()) as response:
        return response.read()


def check(*, current: str, asset_name: Callable[[str], str],
          fetch: Callable[[str], bytes] = _fetch,
          candidates: bool | None = None) -> AppRelease | None:
    """The newest installable release above `current`, or None. Never raises:
    an update check that fails is the same as no update."""
    try:
        releases = json.loads(fetch(RELEASES_URL))
        if not isinstance(releases, list):
            return None
        picked = pick_release(releases, current=current, asset_name=asset_name,
                               candidates=candidates)
        if picked is None:
            return None
        version, installer, sums = picked
        digest = _digest_for(fetch(sums["browser_download_url"]).decode("utf-8", "replace"),
                             installer["name"])
        if digest is None:
            return None
        return AppRelease(version, installer["browser_download_url"], digest)
    except Exception:
        return None
