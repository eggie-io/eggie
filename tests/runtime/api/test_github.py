import io
import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from eggie_api.infra.github import (GitHub, GitHubError, GitHubUnavailable,
                                    auth_failed, clone_argv, git_argv,
                                    identity_from, origin_repo, origin_url,
                                    redact, repo_from_url, uploaded, valid_repo)


class Reply:
    def __init__(self, body, status=200, headers=None):
        self.status = status
        self._raw = json.dumps(body).encode()
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Opener:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def http_error(status, body):
    return urllib.error.HTTPError("https://x", status, "err", Message(),
                                  io.BytesIO(json.dumps(body).encode()))


def gh(*replies):
    opener = Opener(*replies)
    return GitHub("https://gh.test", "https://api.gh.test", opener=opener), opener


def test_a_device_token_error_sent_with_status_200_is_raised_with_its_code():
    client, _ = gh(Reply({"error": "slow_down", "interval": 10}))
    with pytest.raises(GitHubError) as caught:
        client.device_token("cid", "dc")
    assert (caught.value.code, caught.value.interval) == ("slow_down", 10)


def test_a_401_is_bad_credentials():
    client, _ = gh(http_error(401, {"message": "Bad credentials"}))
    with pytest.raises(GitHubError) as caught:
        client.user("tok")
    assert caught.value.code == "bad_credentials"


def test_a_network_failure_is_unavailable_not_an_error():
    client, _ = gh(OSError("no route"))
    with pytest.raises(GitHubUnavailable):
        client.user("tok")


def test_repos_reports_more_pages_from_the_link_header():
    page = [{"full_name": "octo/app", "private": True, "description": None,
             "updated_at": "2026-09-20T10:00:00Z"}]
    client, opener = gh(
        Reply(page, headers={"Link": '<https://api.gh.test/user/repos?page=2>; rel="next"'}),
        Reply(page))
    assert client.repos("tok", 1) == (page, True)
    assert client.repos("tok", 2) == (page, False)
    url = opener.requests[0].full_url
    assert "sort=updated" in url and "tok" not in url


def test_identity_falls_back_to_login_and_the_noreply_address():
    assert identity_from({"login": "octo", "id": 42, "name": "", "email": None}) == {
        "login": "octo", "gh_id": 42, "name": "octo",
        "email": "42+octo@users.noreply.github.com"}
    assert identity_from({"login": "octo", "id": 42, "name": "Octo Cat",
                          "email": "octo@example.com"})["email"] == "octo@example.com"


@pytest.mark.parametrize("name", ["../x", "a/b/c", "https://github.com/a/b",
                                  "a/..", "", "a b/c", "-x/y"])
def test_repo_names_that_are_not_owner_slash_name_are_refused(name):
    assert not valid_repo(name)


def test_clone_argv_keeps_the_token_out_of_argv_and_the_url():
    argv = clone_argv("octo/app", Path("/opt/eggie/projects/app"))
    assert "https://github.com/octo/app.git" in argv
    assert not any("@github.com" in word for word in argv)
    assert "$EGGIE_GH_TOKEN" in " ".join(argv)
    assert argv[-1] == "/opt/eggie/projects/app"


def test_redact_and_auth_failed():
    assert redact("x gho_abc y", "gho_abc") == "x [token] y"
    assert redact("nothing", "") == "nothing"
    assert auth_failed("fatal: Authentication failed for 'https://github.com/a/b.git/'")
    assert not auth_failed("fatal: repository 'x' not found")


@pytest.mark.parametrize("url", [
    "https://github.com/Octo/App.git",
    "https://github.com/octo/app",
    "https://github.com/octo/app/",
    "https://x-access-token:secret@github.com/octo/app.git",
    "git@github.com:octo/app.git",
    "ssh://git@github.com/octo/app.git",
])
def test_github_remote_urls_resolve_to_lower_case_owner_slash_name(url):
    assert repo_from_url(url) == "octo/app"


@pytest.mark.parametrize("url", [
    "https://gitlab.com/octo/app.git",
    "https://github.com/octo",
    "https://github.com/octo/app/tree/main",
    "/srv/git/app.git",
    "",
])
def test_anything_but_a_github_repo_url_is_not_a_repo(url):
    assert repo_from_url(url) is None


def test_origin_is_read_from_the_origin_section_only(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(
        '[core]\n\tbare = false\n'
        '[remote "upstream"]\n\turl = https://github.com/someone/else.git\n'
        '[remote "origin"]\n\turl = https://github.com/Octo/App.git\n'
        '\tfetch = +refs/heads/*:refs/remotes/origin/*\n')
    assert origin_repo(tmp_path) == "octo/app"


def test_a_folder_without_a_readable_origin_has_none(tmp_path):
    assert origin_repo(tmp_path) is None
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_bytes(b"\xff\xfe[remote")
    assert origin_repo(tmp_path) is None


def test_create_repo_sends_private_json_and_returns_the_repo():
    client, opener = gh(Reply({"full_name": "octo/app"}, 201))
    assert client.create_repo("tok", "app")["full_name"] == "octo/app"
    request = opener.requests[0]
    assert (request.get_method(), request.full_url) == ("POST", "https://api.gh.test/user/repos")
    assert json.loads(request.data) == {"name": "app", "private": True}
    assert request.get_header("Content-type") == "application/json"


def test_a_name_that_already_exists_is_name_taken():
    client, _ = gh(http_error(422, {"message": "Repository creation failed.", "errors": [
        {"resource": "Repository", "field": "name",
         "message": "name already exists on this account"}]}))
    with pytest.raises(GitHubError) as caught:
        client.create_repo("tok", "app")
    assert caught.value.code == "name_taken"


def test_another_422_is_not_name_taken():
    client, _ = gh(http_error(422, {"message": "Validation Failed", "errors": [
        {"message": "name is too long"}]}))
    with pytest.raises(GitHubError) as caught:
        client.create_repo("tok", "app")
    assert caught.value.code == "http_422" and "too long" in caught.value.message


def test_repo_exists_is_false_on_404_and_true_on_200():
    client, opener = gh(http_error(404, {"message": "Not Found"}), Reply({"id": 1}))
    assert client.repo_exists("tok", "octo/app") is False
    assert client.repo_exists("tok", "octo/app") is True
    assert opener.requests[0].full_url == "https://api.gh.test/repos/octo/app"


def test_uploaded_needs_a_remote_tracking_ref(tmp_path):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "config").write_text('[remote "origin"]\n\turl = https://github.com/octo/app.git\n')
    assert origin_url(tmp_path) == "https://github.com/octo/app.git"
    assert not uploaded(tmp_path)
    (git / "refs" / "remotes" / "origin").mkdir(parents=True)
    assert not uploaded(tmp_path)
    (git / "packed-refs").write_text("# pack-refs\nabc123 refs/remotes/origin/main\n")
    assert uploaded(tmp_path)
    (git / "packed-refs").unlink()
    (git / "refs" / "remotes" / "origin" / "main").write_text("abc123\n")
    assert uploaded(tmp_path)


def test_git_argv_runs_with_a_shared_umask_and_no_hooks():
    argv = git_argv(Path("/p/app"), "status")
    assert argv[:3] == ["sh", "-c", 'umask 002 && exec "$@"']
    assert argv[argv.index("git"):argv.index("git") + 3] == ["git", "-C", "/p/app"]
    assert "safe.directory=*" in argv and "core.hooksPath=/dev/null" in argv
    assert argv[-1] == "status"
    assert not any("credential" in word for word in argv)


def test_git_argv_with_token_keeps_it_out_of_argv():
    argv = git_argv(Path("/p/app"), "push", "-u", "origin", "main", token=True)
    assert "$EGGIE_GH_TOKEN" in " ".join(argv)
    assert argv[-4:] == ["push", "-u", "origin", "main"]
