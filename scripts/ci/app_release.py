#!/usr/bin/env python3
"""What the Release app workflow builds, and the candidate stamp it builds with.

    app_release.py plan --kind public --version 0.3.6
    app_release.py plan --kind candidate
    app_release.py stamp rc.2

`plan` refuses anything that must not ship and prints what will: a public
release (app-v0.3.6, from main only) or the next candidate of the version in
the code (app-v0.3.6-rc.N, from dev or main). `stamp` writes the candidate into
host/core/constants.py of the checkout being built, so the frozen app knows
which candidate it is and, built from dev, that it brings dev's runtime. Standard library only: it runs on the runners' own
Python before anything is installed.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PYPROJECT = REPO / "pyproject.toml"
CONSTANTS = REPO / "host" / "core" / "constants.py"

_PUBLIC = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_CANDIDATE = re.compile(r"rc\.([1-9]\d*)")
PUBLIC_BRANCHES = ("refs/heads/main",)
# main too: an urgent fix for a published release is tried as a candidate there.
CANDIDATE_BRANCHES = ("refs/heads/dev", "refs/heads/main")
# The runtime a candidate brings: main's is an urgent fix for the public one.
RUNTIME_REFS = {"refs/heads/dev": "dev", "refs/heads/main": ""}


class Refused(Exception):
    """This must not be built; the message says what to do instead."""


@dataclass(frozen=True)
class Plan:
    version: str    # 0.3.6: what pyproject.toml and the installers' metadata say
    candidate: str  # rc.2, or "" for a public release
    name: str       # 0.3.6-rc.2: the tag, the release title and the installer names

    @property
    def tag(self) -> str:
        return f"app-v{self.name}"


def _number(version: str) -> tuple[int, int, int]:
    return tuple(int(n) for n in _PUBLIC.fullmatch(version).groups())


def plan(*, kind: str, ref: str, requested: str, pyproject: str, constant: str,
         tags: list[str]) -> Plan:
    if not _PUBLIC.fullmatch(pyproject) or pyproject != constant:
        raise Refused(f"pyproject.toml has version '{pyproject}' and APP_VERSION is '{constant}': "
                      "they must be the same X.Y.Z")
    if requested and not _PUBLIC.fullmatch(requested):
        raise Refused(f"version must be X.Y.Z, not '{requested}'")
    if requested and requested != pyproject:
        # The frozen app reports APP_VERSION and the installers are named from
        # pyproject.toml; a mismatch would ship an app that offers itself as
        # its own update.
        raise Refused(f"bump both to {requested} first: pyproject.toml and APP_VERSION say {pyproject}")
    version = pyproject

    public = sorted(_number(t[5:]) for t in tags if _PUBLIC.fullmatch(t[5:]) and t.startswith("app-v"))
    if f"app-v{version}" in tags:
        hint = (": set the next version on dev before building a candidate"
                if kind == "candidate" else "")
        raise Refused(f"app-v{version} already exists{hint}")
    if public and _number(version) < public[-1]:
        latest = ".".join(str(n) for n in public[-1])
        raise Refused(f"app-v{version} is not newer than app-v{latest}")

    if kind == "public":
        if not requested:
            raise Refused("a public release needs its version typed in, as a check")
        if ref not in PUBLIC_BRANCHES:
            raise Refused(f"a public release is made on main, not {ref}")
        return Plan(version, "", version)
    if kind != "candidate":
        raise Refused(f"unknown kind '{kind}'")
    if ref not in CANDIDATE_BRANCHES:
        raise Refused(f"a release candidate is built on dev (or main for an urgent fix), not {ref}")
    prefix = f"app-v{version}-"
    taken = [int(m[1]) for t in tags if t.startswith(prefix) and (m := _CANDIDATE.fullmatch(t[len(prefix):]))]
    candidate = f"rc.{max(taken, default=0) + 1}"
    return Plan(version, candidate, f"{version}-{candidate}")


def stamp(candidate: str, ref: str, constants: Path = CONSTANTS) -> None:
    if not _CANDIDATE.fullmatch(candidate):
        raise Refused(f"a candidate is rc.N, not '{candidate}'")
    if ref not in RUNTIME_REFS:
        raise Refused(f"a release candidate is built on dev or main, not '{ref}'")
    text = constants.read_text(encoding="utf-8")
    for name, value in (("APP_CANDIDATE", candidate), ("APP_RUNTIME_REF", RUNTIME_REFS[ref])):
        text, found = re.subn(rf'^{name} = "[^"\n]*"$', f'{name} = "{value}"', text, flags=re.M)
        if found != 1:
            raise Refused(f"{constants} has no single {name} line to stamp")
    constants.write_text(text, encoding="utf-8")


def _first(pattern: str, path: Path) -> str:
    match = re.search(pattern, path.read_text(encoding="utf-8"), re.M)
    return match[1] if match else ""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan_args = commands.add_parser("plan")
    plan_args.add_argument("--kind", required=True, choices=("public", "candidate"))
    plan_args.add_argument("--version", default="")
    commands.add_parser("stamp").add_argument("candidate")
    args = parser.parse_args(argv)
    try:
        if args.command == "stamp":
            stamp(args.candidate, os.environ.get("GITHUB_REF", ""))
            print(f"stamped {args.candidate} into {CONSTANTS.relative_to(REPO)}")
            return 0
        tags = subprocess.run(["git", "-C", str(REPO), "tag", "-l", "app-v*"], check=True,
                              capture_output=True, text=True).stdout.split()
        result = plan(kind=args.kind, ref=os.environ.get("GITHUB_REF", ""),
                      requested=args.version.strip(),
                      pyproject=_first(r'^version = "(.*)"$', PYPROJECT),
                      constant=_first(r'^APP_VERSION = "(.*)"$', CONSTANTS), tags=tags)
    except Refused as refusal:
        print(f"::error::{refusal}", file=sys.stderr)
        return 1
    lines = [f"version={result.version}", f"candidate={result.candidate}", f"name={result.name}"]
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
    print(f"building {result.tag}" + (" (release candidate, pre-release)" if result.candidate else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
