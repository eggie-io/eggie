from __future__ import annotations

import os
import uuid
from pathlib import Path

from ..domain.github_publish import (MAX_FILE_BYTES, ignore_text, last_line,
                                     name_candidates, push_problem, secret_paths,
                                     valid_repo_name)
from ..errors import Conflict, EggieError, Invalid, Upstream
from ..infra import docker
from ..infra.github import (GitHubError, GitHubUnavailable, auth_failed, git_argv,
                            https_remote, origin_url, redact, repo_from_url, uploaded)
from .github_link import GitHubLink, github_down, reconnect_needed
from .jobs import JobFailed
from .lifecycle import LifecycleService
from .loader import ProjectLoader
from .locks import ProjectLocks

COMMIT_MESSAGE = "Put on GitHub"
OFFLINE = "GitHub can't be reached. Check the internet connection and try again."
RECONNECT = "GitHub stopped accepting Eggie's access. Reconnect GitHub and try again."


def _mb(size: int) -> str:
    return f"{size / (1024 * 1024):.0f} MB"


class GitHubPublish:
    """Puts a project on GitHub: git init, a private repository, the first upload.
    origin in .git/config is the only record, so a retry after a created
    repository goes straight to the upload."""

    def __init__(self, loader: ProjectLoader, github_link: GitHubLink, github,
                 lifecycle: LifecycleService, locks: ProjectLocks, runner):
        self._loader = loader
        self._link = github_link
        self._github = github
        self._lifecycle = lifecycle
        self._locks = locks
        self._runner = runner

    def suggestion(self, project_id: str, name: str | None) -> dict:
        self._loader.require(project_id)
        token = self._link.require_token()
        existing = self._github_origin(self._loader.dir(project_id))
        if existing:
            return {"suggested_name": existing.split("/")[1], "existing": existing}
        base = name if name and valid_repo_name(name) else project_id
        return {"suggested_name": self._free_name(token, name_candidates(base)),
                "existing": None}

    @staticmethod
    def _github_origin(folder: Path) -> str | None:
        url = origin_url(folder)
        return repo_from_url(url) if url else None

    def start(self, project_id: str, name: str) -> dict:
        self._loader.require(project_id)
        folder = self._loader.dir(project_id)
        if not folder.is_dir():
            raise Conflict("folder_missing", "this project's folder is gone")
        if not valid_repo_name(name):
            raise Invalid("invalid_repo_name", "A repository name can use letters, digits, "
                          "'.', '-' and '_', up to 100 characters.")
        url = origin_url(folder)
        existing = repo_from_url(url) if url else None
        if url and existing is None:
            raise Conflict("remote_elsewhere", "This project is already connected to a "
                           "Git server other than GitHub.")
        if existing and uploaded(folder):
            raise Conflict("already_on_github", f"This project is already on GitHub as {existing}.")
        if existing and name.lower() != existing.split("/")[1]:
            raise Conflict("github_origin_set", f"This project already points at {existing} "
                           "on GitHub, so Eggie uploads it there.")
        token = self._link.require_token()
        identity = self._link.identity()
        if existing is None and self._exists(token, f"{identity['login']}/{name}"):
            candidates = name_candidates(name)
            next(candidates)
            free = self._free_name(token, candidates)
            raise Conflict("github_name_taken", f"You already have a repository called "
                           f"{name} on GitHub. Try {free}.")

        def work(write):
            try:
                write.phase("preparing")
                branch = self._prepare(folder, identity)
                if existing is None:
                    # origin first: a create whose answer is lost is still on record,
                    # so the retry finds the repository instead of making another.
                    full_name = f"{identity['login']}/{name}"
                    self._git(folder, "remote", "add", "origin", https_remote(full_name),
                              what="connect the repository")
                    write.phase("creating")
                    full_name = self._create(folder, token, name, ours=True)
                else:
                    full_name = existing
                    # An ssh or credential-carrying URL would bypass Eggie's sign-in.
                    self._git(folder, "remote", "set-url", "origin", https_remote(existing),
                              what="connect the repository")
                    if not self._exists_in_job(token, existing):
                        if existing.split("/")[0] != identity["login"].lower():
                            raise JobFailed(f"{existing} isn't on GitHub, or your account can't "
                                            "see it. Ask your coding agent to fix where this "
                                            "project uploads to, then try again.")
                        write.phase("creating")
                        full_name = self._create(folder, token, existing.split("/")[1],
                                                 ours=False)
                write.phase("uploading")
                self._push(folder, branch, token)
                return {"repo": full_name}
            finally:
                self._locks.release(project_id)

        return {"job_id": self._lifecycle.submit_locked(project_id, work, "github")}

    def _free_name(self, token: str, candidates) -> str:
        login = self._link.identity()["login"]
        last = None
        for candidate in candidates:
            last = candidate
            if not self._exists(token, f"{login}/{candidate}"):
                return candidate
        return f"{last}-{uuid.uuid4().hex[:4]}"

    def _exists(self, token: str, full_name: str) -> bool:
        try:
            return self._github.repo_exists(token, full_name)
        except GitHubUnavailable:
            raise github_down() from None
        except GitHubError as e:
            if e.code == "bad_credentials":
                self._link.mark_bad_if_current(token)
                raise reconnect_needed() from None
            raise Upstream("github_error", f"GitHub would not answer: {e.message or e.code}") from None

    def _exists_in_job(self, token: str, full_name: str) -> bool:
        try:
            return self._exists(token, full_name)
        except EggieError as e:
            raise JobFailed(e.message) from None

    def _git(self, folder: Path, *args: str, what: str) -> str:
        result = self._runner.exec(git_argv(folder, *args))
        if not result.ok:
            output = (result.stderr or result.stdout).strip()
            raise JobFailed(f"Git could not {what}: {output}")
        return result.stdout

    def _prepare(self, folder: Path, identity: dict) -> str:
        problem = docker.ensure_writable(self._runner, folder, (".", ".gitignore", ".git"))
        if problem:
            raise JobFailed(problem)
        if not (folder / ".git").exists():
            self._git(folder, "init", "-q", "-b", "main", "--shared=group", what="start")
        branch = self._runner.exec(git_argv(folder, "symbolic-ref", "-q", "--short", "HEAD"))
        if not branch.ok:
            raise JobFailed("This project's Git is not on a branch, so Eggie can't upload it. "
                            "Ask your coding agent to switch it back to its main branch, "
                            "then try again.")
        self._extend_ignore(folder)
        self._git(folder, "add", "-A", what="collect the project's files")

        staged = [p for p in self._git(folder, "ls-files", "-z", what="list the files")
                  .split("\0") if p]
        history = self._git(folder, "log", "--all", "--format=", "--name-only", "-z",
                            what="read the history")
        found = secret_paths([*staged, *(p.strip() for p in history.replace("\n", "\0")
                                         .split("\0") if p.strip())])
        if found:
            raise JobFailed(f"This project's saved history holds {', '.join(found)}, which can "
                            "contain secrets, so nothing was uploaded. Ask your coding agent to "
                            "take it out of the Git history, then try again.")
        for path in staged:
            try:
                size = (folder / path).lstat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                raise JobFailed(f"{path} is {_mb(size)}, and GitHub takes files up to 100 MB, "
                                "so nothing was uploaded. Ask your coding agent to keep it out "
                                "of Git, then try again.")

        has_head = self._runner.exec(git_argv(folder, "rev-parse", "-q", "--verify", "HEAD")).ok
        changed = not has_head or not self._runner.exec(
            git_argv(folder, "diff", "--cached", "--quiet")).ok
        if changed:
            self._git(folder, "-c", f"user.name={identity['name']}",
                      "-c", f"user.email={identity['email']}",
                      "commit", "-q", "--allow-empty", "-m", COMMIT_MESSAGE,
                      what="save the project's files")
        return branch.stdout.strip()

    @staticmethod
    def _extend_ignore(folder: Path) -> None:
        ignore = folder / ".gitignore"
        try:
            text = ignore_text(ignore.read_text() if ignore.is_file() else None)
            if text is None:
                return
            # Replaced, not written in place: an agent's file may be read-only to
            # this uid while the folder itself is group-writable.
            tmp = folder / f".gitignore.eggie-{uuid.uuid4().hex[:8]}"
            tmp.write_text(text)
            os.replace(tmp, ignore)
        except (OSError, UnicodeDecodeError) as e:
            raise JobFailed(f"Eggie couldn't update this project's .gitignore ({e}). Ask your "
                            "coding agent to make it writable, then try again.") from None

    def _create(self, folder: Path, token: str, name: str, *, ours: bool) -> str:
        try:
            return self._github.create_repo(token, name)["full_name"]
        except GitHubUnavailable:
            # Kept: GitHub may have made the repository before the answer was lost.
            raise JobFailed(OFFLINE) from None
        except GitHubError as e:
            # A 5xx or an unreadable answer may also come after the repository was made;
            # origin stays so the retry finds it. Only an origin this job added goes.
            maybe_made = e.status >= 500 or e.code == "bad_response"
            if ours and not maybe_made:
                self._runner.exec(git_argv(folder, "remote", "remove", "origin"))
            if e.code == "name_taken":
                raise JobFailed(f"A repository called {name} appeared on your GitHub meanwhile. "
                                "Pick another name and try again.") from None
            if e.code == "bad_credentials":
                self._link.mark_bad_if_current(token)
                raise JobFailed(RECONNECT) from None
            raise JobFailed(f"GitHub would not make the repository: {e.message or e.code}") from None

    def _push(self, folder: Path, branch: str, token: str) -> None:
        result = self._runner.exec(git_argv(folder, "push", "-u", "origin", branch, token=True),
                                   env={"EGGIE_GH_TOKEN": token, "GIT_TERMINAL_PROMPT": "0"})
        if result.ok:
            return
        output = redact((result.stderr or result.stdout).strip(), token)
        if auth_failed(output):
            self._link.confirm_bad(token)
            raise JobFailed(RECONNECT)
        problem = push_problem(output)
        if problem == "too_big":
            raise JobFailed("A file in this project's history is too big for GitHub (over "
                            "100 MB), so the upload stopped. Ask your coding agent to take it "
                            "out of Git, then try again.")
        if problem == "offline":
            raise JobFailed(OFFLINE)
        if problem == "rejected":
            raise JobFailed("The repository on GitHub already has changes this project doesn't, "
                            "so nothing was uploaded. Ask your coding agent to bring them in, "
                            "then try again.")
        raise JobFailed(f"GitHub refused the upload: {last_line(output)}")
