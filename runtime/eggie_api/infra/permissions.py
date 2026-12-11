"""Opens the paths Eggie writes in a project to the docker group.

`cp` and `rsync` keep the source's 644/755, which overrides both the umask and
the projects folder's default ACL, so the API (uid 1000) can't write there.
`repair` runs as root, in a container of the API's own image.

"." is the project folder alone; any other path is taken with everything
under it. Symlinks are never followed: their targets may be outside the project.
"""
from __future__ import annotations

import argparse
import os
import stat
from collections.abc import Iterator, Sequence
from pathlib import Path


def _wanted(mode: int) -> int:
    if stat.S_ISDIR(mode):
        return 0o2070
    # Write only where the owner has it: git keeps its objects 0444 for everyone.
    return 0o040 | (0o020 if mode & 0o200 else 0) | (0o010 if mode & 0o111 else 0)


def _entries(project: Path, rel: str) -> Iterator[tuple[Path, os.stat_result]]:
    top = project / rel
    try:
        st = top.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        return
    yield top, st
    if rel == "." or not stat.S_ISDIR(st.st_mode):
        return
    for folder, dirs, files in os.walk(top):
        for name in (*dirs, *files):
            path = Path(folder) / name
            st = path.lstat()
            if not stat.S_ISLNK(st.st_mode):
                yield path, st


def _ok(st: os.stat_result, gid: int) -> bool:
    wanted = _wanted(st.st_mode)
    return st.st_gid == gid and st.st_mode & wanted == wanted


def needs_repair(project: Path, paths: Sequence[str], gid: int) -> list[str]:
    needed = []
    for rel in paths:
        try:
            ok = all(_ok(st, gid) for _, st in _entries(project, rel))
        except PermissionError:
            # A folder copied in 0700 can't even be looked into from here.
            ok = False
        if not ok:
            needed.append(rel)
    return needed


def repair(project: Path, paths: Sequence[str], gid: int) -> None:
    for rel in paths:
        for path, st in _entries(project, rel):
            if _ok(st, gid):
                continue
            os.chown(path, -1, gid, follow_symlinks=False)
            os.chmod(path, (st.st_mode & 0o7777) | _wanted(st.st_mode))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="eggie_api.infra.permissions")
    parser.add_argument("--gid", type=int, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)
    repair(args.project, args.paths, args.gid)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
