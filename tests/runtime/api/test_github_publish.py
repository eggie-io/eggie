import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eggie_api.errors import EggieError
from eggie_api.infra import permissions
from eggie_api.infra.db import Database
from eggie_api.infra.docker import DOCKER
from eggie_api.infra.github import GitHubError, GitHubUnavailable
from eggie_api.infra.repos import Repos
from eggie_api.infra.runner import Completed, LocalRunner
from eggie_api.rest.app import create_app
from eggie_api.services.github_link import GitHubLink
from tests.runtime.api.conftest import AUTH, BROWSER, FakeProbe
from tests.runtime.api.fake_github import CODE, TOKEN, USER, FakeGitHub, err
from tests.runtime.api.test_api_public import ORIGIN

REMOTE = "https://github.com/octo/app.git"
OK = Completed(0, "", "")
OFFLINE = Completed(128, "", "fatal: unable to access 'https://github.com/octo/app.git/': "
                             "Could not resolve host: github.com")


class GitRunner:
    """Runs git for real; a push gets the next scripted reply and, when it
    succeeds, the remote-tracking ref a real push would leave."""

    def __init__(self, *pushes):
        self.local = LocalRunner()
        self.pushes = list(pushes)
        self.push_calls = []
        self.docker_runs = []
        self.repair = None

    def exec(self, argv, *, root=False, env=None):
        if argv[0] == DOCKER:
            return self._root_container(argv)
        if "push" in argv:
            self.push_calls.append((argv, env))
            reply = self.pushes.pop(0)
            if reply.ok:
                directory = Path(argv[argv.index("-C") + 1])
                branch = git(directory, "symbolic-ref", "--short", "HEAD")
                ref = directory / ".git" / "refs" / "remotes" / "origin" / branch
                ref.parent.mkdir(parents=True, exist_ok=True)
                ref.write_text(git(directory, "rev-parse", "HEAD") + "\n")
            return reply
        return self.local.exec(argv, root=root, env=env)

    def _root_container(self, argv):
        """Runs the permissions repair in-process, as the root container would."""
        self.docker_runs.append(argv)
        if "inspect" in argv:
            return Completed(0, "eggie-api:test\n", "")
        if self.repair is not None:
            return self.repair
        permissions.main(argv[argv.index("-m") + 2:])
        return OK


def git(directory, *args):
    return subprocess.run(["git", "-C", str(directory), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def make(env, runner, **scripts):
    github = FakeGitHub(device_code=[CODE], device_token=[{"access_token": TOKEN}],
                        user=[USER], **scripts)
    repos = Repos.open(Database(env.config.state_db.with_name("pub.db")))
    link = GitHubLink(repos.github, github, client_id="cid",
                      directory=env.config.state_db.with_name("github"),
                      spawn=lambda fn: None)
    link.connect()
    link.poll_once()
    app = create_app(config=env.config, runner=runner, repos=repos,
                     http_probe=FakeProbe(), github=github, github_link=link)
    return app.state.services, github, app


def project(services, env, pid="app"):
    folder = env.config.projects_root / pid
    folder.mkdir(parents=True, exist_ok=True)
    services.repos.projects.add(pid, str(folder), env.config.domain)
    return folder


def run(services, pid="app", name="app"):
    job_id = services.github_publish.start(pid, name)["job_id"]
    services.jobs.wait(job_id, timeout=10)
    return services.jobs.get(job_id).as_dict()


def payload(services, pid="app"):
    return services.projects.get(pid)


def test_a_folder_without_git_ends_up_committed_with_the_ignore_rules_and_uploaded(env):
    services, github, _ = make(env, GitRunner(OK), repo_exists=[False],
                               create_repo=[{"full_name": "octo/app"}])
    folder = project(services, env)
    (folder / "index.html").write_text("hi")
    (folder / ".env").write_text("KEY=secret")
    (folder / ".eggie").mkdir()
    (folder / ".eggie" / "overlay.yml").write_text("services: {}")

    job = run(services)

    assert job["state"] == "done", job
    assert job["result"] == {"repo": "octo/app"}
    tracked = git(folder, "ls-files").splitlines()
    assert sorted(tracked) == [".gitignore", "index.html"]
    assert git(folder, "log", "--format=%an <%ae>|%s") == \
        "Octo Cat <42+octo@users.noreply.github.com>|Put on GitHub"
    assert git(folder, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(folder, "remote", "get-url", "origin") == REMOTE
    argv, push_env = services.runner.push_calls[0]
    assert TOKEN not in " ".join(argv) and push_env["EGGIE_GH_TOKEN"] == TOKEN
    assert TOKEN not in (folder / ".git" / "config").read_text()
    assert payload(services)["repo"] == "octo/app"


def test_an_agent_repo_on_master_uploads_master_with_uncommitted_work_committed(env):
    services, github, _ = make(env, GitRunner(OK), repo_exists=[False],
                               create_repo=[{"full_name": "octo/app"}])
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "master")
    (folder / "a.txt").write_text("1")
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=Agent", "-c", "user.email=a@x", "commit", "-qm", "first")
    (folder / "b.txt").write_text("2")

    assert run(services)["state"] == "done"

    assert git(folder, "log", "--format=%s").splitlines() == ["Put on GitHub", "first"]
    assert git(folder, "status", "--porcelain") == ""
    argv, _ = services.runner.push_calls[0]
    assert argv[-1] == "master"


def test_a_env_in_history_stops_before_anything_is_created(env):
    services, github, _ = make(env, GitRunner(), repo_exists=[False])
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    (folder / ".env").write_text("KEY=secret")
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=A", "-c", "user.email=a@x", "commit", "-qm", "oops")
    git(folder, "rm", "-q", "--cached", ".env")
    git(folder, "-c", "user.name=A", "-c", "user.email=a@x", "commit", "-qm", "untrack")

    job = run(services)

    assert job["state"] == "failed" and ".env" in job["detail"]
    assert not any(call[0] == "create_repo" for call in github.calls)
    assert services.runner.push_calls == []


def test_a_file_over_100_mb_stops_before_anything_is_created(env):
    services, github, _ = make(env, GitRunner(), repo_exists=[False])
    folder = project(services, env)
    with open(folder / "video.mp4", "wb") as f:
        f.truncate(100 * 1024 * 1024 + 1)

    job = run(services)

    assert job["state"] == "failed" and "video.mp4" in job["detail"]
    assert not any(call[0] == "create_repo" for call in github.calls)


def test_a_retry_after_a_failed_upload_only_uploads(env):
    services, github, _ = make(env, GitRunner(OFFLINE, OK), repo_exists=[False, True],
                               create_repo=[{"full_name": "octo/app"}])
    folder = project(services, env)
    (folder / "index.html").write_text("hi")

    first = run(services)
    assert first["state"] == "failed" and "internet" in first["detail"]
    assert payload(services)["repo"] is None

    assert run(services)["state"] == "done"
    assert [c[0] for c in github.calls].count("create_repo") == 1
    assert payload(services)["repo"] == "octo/app"


def test_a_taken_name_is_refused_with_a_free_one(env):
    services, github, _ = make(env, GitRunner(), repo_exists=[True, True, False])
    project(services, env)
    with pytest.raises(EggieError) as caught:
        services.github_publish.start("app", "app")
    assert caught.value.code == "github_name_taken" and "app-3" in caught.value.message
    assert not any(call[0] == "create_repo" for call in github.calls)


def test_the_suggested_name_is_the_first_free_one(env):
    services, *_ = make(env, GitRunner(), repo_exists=[True, False])
    project(services, env)
    assert services.github_publish.suggestion("app", None) == {"suggested_name": "app-2", "existing": None}


def test_a_gitlab_origin_is_neither_badged_nor_offered(env):
    services, *_ = make(env, GitRunner())
    folder = project(services, env)
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", "https://gitlab.com/octo/app.git")
    shown = payload(services)
    assert (shown["repo"], shown["remote_elsewhere"]) == (None, True)
    with pytest.raises(EggieError) as caught:
        services.github_publish.start("app", "app")
    assert caught.value.code == "remote_elsewhere"


def test_detached_head_fails_plainly(env):
    services, github, _ = make(env, GitRunner(), repo_exists=[False])
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    (folder / "a.txt").write_text("1")
    git(folder, "add", "-A")
    git(folder, "-c", "user.name=A", "-c", "user.email=a@x", "commit", "-qm", "first")
    git(folder, "checkout", "-q", "--detach")

    job = run(services)

    assert job["state"] == "failed" and "branch" in job["detail"]
    assert not any(call[0] == "create_repo" for call in github.calls)


def test_github_unreachable_before_the_job_says_so(env):
    services, *_ = make(env, GitRunner(), repo_exists=[GitHubUnavailable("x")])
    project(services, env)
    with pytest.raises(EggieError) as caught:
        services.github_publish.start("app", "app")
    assert caught.value.code == "github_unavailable"


def test_routes_are_console_only(env):
    services, _, app = make(env, GitRunner(), repo_exists=[False])
    project(services, env)
    services.repos.account.update(access_token="at", refresh_token="rt",
                                  access_expires_at=10**12, org_id="org-1")
    client = TestClient(app, headers=AUTH)
    assert client.get("/projects/app/github").status_code == 404
    code = client.post("/sessions/handoff").json()["code"]
    browser = TestClient(app, headers={**BROWSER, **ORIGIN})
    browser.post("/api/session", json={"code": code})
    resp = browser.get("/api/projects/app/github")
    assert resp.json() == {"suggested_name": "app", "existing": None}, resp.text


def test_the_suggestion_names_the_repository_origin_already_points_at(env):
    services, *_ = make(env, GitRunner())
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", REMOTE)
    assert services.github_publish.suggestion("app", None) == \
        {"suggested_name": "app", "existing": "octo/app"}


def test_a_name_other_than_the_existing_origin_is_refused(env):
    services, *_ = make(env, GitRunner())
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", REMOTE)
    with pytest.raises(EggieError) as caught:
        services.github_publish.start("app", "app-2")
    assert caught.value.code == "github_origin_set" and "octo/app" in caught.value.message


def test_a_retry_after_a_lost_create_answer_uploads_to_that_repository(env):
    services, github, _ = make(env, GitRunner(OK), repo_exists=[False, True],
                               create_repo=[GitHubUnavailable("timed out")])
    folder = project(services, env)
    (folder / "index.html").write_text("hi")

    first = run(services)
    assert first["state"] == "failed" and "internet" in first["detail"]

    assert run(services)["state"] == "done"
    assert [c[0] for c in github.calls].count("create_repo") == 1
    assert payload(services)["repo"] == "octo/app"


def test_a_name_taken_inside_the_job_leaves_no_origin_behind(env):
    services, github, _ = make(env, GitRunner(), repo_exists=[False],
                               create_repo=[err("name_taken")])
    folder = project(services, env)
    (folder / "index.html").write_text("hi")
    job = run(services)
    assert job["state"] == "failed" and "Pick another name" in job["detail"]
    assert "origin" not in git(folder, "remote")


def test_a_read_only_gitignore_is_still_extended(env):
    services, *_ = make(env, GitRunner(OK), repo_exists=[False],
                        create_repo=[{"full_name": "octo/app"}])
    folder = project(services, env)
    ignore = folder / ".gitignore"
    ignore.write_text("node_modules\n")
    ignore.chmod(0o444)
    (folder / ".env").write_text("KEY=secret")

    assert run(services)["state"] == "done"
    assert ".env" in ignore.read_text()
    assert ".env" not in git(folder, "ls-files").splitlines()


def test_an_ssh_origin_is_uploaded_over_https_with_a_time_limit(env):
    services, *_ = make(env, GitRunner(OK), repo_exists=[True])
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", "git@github.com:octo/app.git")
    (folder / "a.txt").write_text("1")

    assert run(services)["state"] == "done"
    assert git(folder, "remote", "get-url", "origin") == REMOTE
    argv, _ = services.runner.push_calls[0]
    assert "http.lowSpeedTime=60" in argv


def test_a_rejected_upload_says_github_has_other_work(env):
    rejected = Completed(1, "", "To https://github.com/octo/app.git\n ! [rejected] main -> main (fetch first)\n"
                                "hint: See the 'Note about fast-forwards' in 'git push --help' for details.")
    services, *_ = make(env, GitRunner(rejected), repo_exists=[False],
                        create_repo=[{"full_name": "octo/app"}])
    project(services, env)
    job = run(services)
    assert job["state"] == "failed" and "already has" in job["detail"]
    assert "hint:" not in job["detail"]


def test_a_server_error_on_create_keeps_origin_so_the_retry_finds_the_repository(env):
    services, github, _ = make(env, GitRunner(OK), repo_exists=[False, True],
                               create_repo=[GitHubError("http_502", "Bad Gateway", 502)])
    folder = project(services, env)
    (folder / "index.html").write_text("hi")
    assert run(services)["state"] == "failed"
    assert run(services)["state"] == "done"
    assert [c[0] for c in github.calls].count("create_repo") == 1


def test_a_failed_create_keeps_an_origin_the_agent_set(env):
    services, *_ = make(env, GitRunner(), repo_exists=[False],
                        create_repo=[GitHubError("http_422", "name too long", 422)])
    folder = project(services, env)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", REMOTE)
    assert run(services)["state"] == "failed"
    assert git(folder, "remote", "get-url", "origin") == REMOTE


def test_an_unwritable_project_fails_with_the_fix(env):
    runner = GitRunner()
    runner.repair = Completed(1, "", "chmod: denied")
    services, *_ = make(env, runner, repo_exists=[False])
    folder = project(services, env)
    folder.chmod(0o755)
    (folder / ".gitignore").write_text("node_modules\n")
    (folder / ".gitignore").chmod(0o644)

    job = run(services)

    assert job["state"] == "failed"
    assert "sudo chmod -R g+rwX" in job["detail"]
    [repair] = [a for a in runner.docker_runs if "run" in a]
    assert repair[-2:] == [".", ".gitignore"]
    assert not (folder / ".git").exists()
