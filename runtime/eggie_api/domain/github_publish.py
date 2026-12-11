"""Rules for putting a project on GitHub: what stays out, what blocks an
upload, which names GitHub takes. No I/O."""
from __future__ import annotations

import re
from typing import Iterable, Iterator

ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template", ".env.dist")
IGNORE_LINES = (".env", ".env.*", *(f"!{name}" for name in ENV_EXAMPLES),
                ".eggie/overlay.yml")
IGNORE_HEADER = "# Kept out of Git by Eggie"
MAX_FILE_BYTES = 100 * 1024 * 1024

_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")


def ignore_text(current: str | None) -> str | None:
    """`.gitignore` with Eggie's missing lines appended; None when none are missing."""
    text = current or ""
    have = {line.strip() for line in text.splitlines()}
    missing = [line for line in IGNORE_LINES if line not in have]
    if not missing:
        return None
    if text and not text.endswith("\n"):
        text += "\n"
    if text:
        text += "\n"
    return text + "\n".join([IGNORE_HEADER, *missing]) + "\n"


def is_secret(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name == ".env" or (name.startswith(".env.") and name not in ENV_EXAMPLES)


def secret_paths(paths: Iterable[str]) -> list[str]:
    return sorted({p for p in paths if is_secret(p)})


def valid_repo_name(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and name not in (".", "..")


def name_candidates(base: str) -> Iterator[str]:
    yield base
    for n in range(2, 21):
        yield f"{base}-{n}"


def push_problem(output: str) -> str:
    lowered = output.lower()
    if "gh001" in lowered or "large files detected" in lowered:
        return "too_big"
    if "[rejected]" in lowered or "fetch first" in lowered or "non-fast-forward" in lowered:
        return "rejected"
    if "could not resolve host" in lowered or "failed to connect" in lowered \
            or "timed out" in lowered:
        return "offline"
    return "other"


def last_line(output: str) -> str:
    """The line of git's output worth showing: an error over the summary under it."""
    lines = [line.strip() for line in output.splitlines()
             if line.strip() and not line.strip().startswith("hint:")]
    for line in reversed(lines):
        if line.startswith(("remote: error:", "! [")):
            return line
    return lines[-1] if lines else "no answer"
