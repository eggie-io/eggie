import json
import time

import pytest
from typer.testing import CliRunner

import host.cli as cli
from host.client import ApiError, ApiUnavailableError
from host.core.cloud.account import CloudAccount
from host.core.cloud.client import CloudClient

runner = CliRunner()

URL = "https://app.test/device?code=ABCD-1234"
CODE = {"device_code": "dc", "user_code": "ABCD-1234", "verification_uri_complete": URL,
        "expires_in": 600, "interval": 5}
TOKENS = {"access_token": "a2", "refresh_token": "r2", "expires_in": 3600, "device_id": "d1"}
ME = {"user": {"email": "ihor@eggie.io", "first_name": "Ihor"}}
DEAD = ApiError("invalid_token", "Access token is invalid or expired.", 401)


class Service:
    """Answers by "METHOD path" from a queue; the last reply repeats."""

    def __init__(self, **routes):
        self.routes = {key: list(replies) for key, replies in routes.items()}
        self.calls = []

    def __call__(self, method, path, body, token):
        key = f"{method} {path}"
        self.calls.append(key)
        queue = self.routes[key]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def signed_in_file(path):
    path.write_text(json.dumps({"device_id": "d1", "access_token": "a1", "refresh_token": "r1",
                                "access_expires_at": time.time() + 3600,
                                "email": "ihor@eggie.io"}))


def run(monkeypatch, tmp_path, service, argv):
    path = tmp_path / "account.json"
    account = CloudAccount(path, call=service, sleep=lambda seconds: None)
    opened = []
    monkeypatch.setattr(cli, "_cloud_factory", lambda: (account, CloudClient(account, service)))
    monkeypatch.setattr(cli, "_open_url", opened.append)
    return runner.invoke(cli.app, argv), opened, path


def test_login_opens_the_page_and_signs_in_on_the_file_the_app_reads(monkeypatch, tmp_path):
    service = Service(**{
        "POST /v1/auth/device/code": [CODE],
        "POST /v1/auth/device/token": [ApiError("authorization_pending", "wait", 400), TOKENS],
        "GET /v1/identity/me": [ME]})
    result, opened, path = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 0
    assert opened == [URL]
    assert URL in result.output and "ABCD-1234" in result.output
    assert "Signed in as ihor@eggie.io." in result.output
    assert CloudAccount(path, call=None).signed_in


def test_login_when_signed_in_says_so_and_starts_nothing(monkeypatch, tmp_path):
    signed_in_file(tmp_path / "account.json")
    service = Service(**{"GET /v1/identity/me": [ME]})
    result, opened, _ = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 0
    assert "Already signed in as ihor@eggie.io." in result.output
    assert opened == [] and service.calls == ["GET /v1/identity/me"]


def test_login_signs_in_again_when_the_session_on_file_was_ended(monkeypatch, tmp_path):
    signed_in_file(tmp_path / "account.json")
    service = Service(**{
        "GET /v1/identity/me": [DEAD, ME],
        "POST /v1/auth/token/refresh": [DEAD],
        "POST /v1/auth/device/code": [CODE],
        "POST /v1/auth/device/token": [TOKENS]})
    result, opened, path = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 0
    assert opened == [URL]
    assert json.loads(path.read_text())["refresh_token"] == "r2"


@pytest.mark.parametrize("code, says", [
    ("access_denied", "denied in the browser"),
    ("expired_token", "Run eggie login again"),
])
def test_login_that_was_not_finished_exits_1_signed_out(monkeypatch, tmp_path, code, says):
    service = Service(**{"POST /v1/auth/device/code": [CODE],
                         "POST /v1/auth/device/token": [ApiError(code, code, 400)]})
    result, _, path = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 1
    assert says in result.output
    assert not path.exists()


def test_login_says_in_one_line_that_the_service_is_out_of_reach(monkeypatch, tmp_path):
    service = Service(**{"POST /v1/auth/device/code": [
        ApiUnavailableError("could not reach the Eggie service (timed out)")]})
    result, opened, _ = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 1
    assert result.output.strip() == "could not reach the Eggie service (timed out)"
    assert opened == []


def test_login_that_is_never_finished_ends_when_the_code_runs_out(monkeypatch, tmp_path):
    now = [1000.0]
    service = Service(**{
        "POST /v1/auth/device/code": [CODE],
        "POST /v1/auth/device/token": [ApiError("authorization_pending", "wait", 400)]})
    account = CloudAccount(tmp_path / "account.json", call=service, clock=lambda: now[0],
                           sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(cli, "_cloud_factory", lambda: (account, CloudClient(account, service)))
    monkeypatch.setattr(cli, "_open_url", lambda url: None)
    result = runner.invoke(cli.app, ["login"])
    assert result.exit_code == 1
    assert "Run eggie login again" in result.output
    assert now[0] == 1000.0 + CODE["expires_in"]


def test_login_ends_signed_in_when_the_app_finishes_its_own_sign_in_first(monkeypatch, tmp_path):
    path = tmp_path / "account.json"
    service = Service(**{"POST /v1/auth/device/code": [CODE]})
    account = CloudAccount(path, call=service, sleep=lambda seconds: signed_in_file(path))
    monkeypatch.setattr(cli, "_cloud_factory", lambda: (account, CloudClient(account, service)))
    monkeypatch.setattr(cli, "_open_url", lambda url: None)
    result = runner.invoke(cli.app, ["login"])
    assert result.exit_code == 0
    assert "Signed in as ihor@eggie.io." in result.output


def test_login_keeps_the_session_when_the_service_cannot_be_asked(monkeypatch, tmp_path):
    signed_in_file(tmp_path / "account.json")
    service = Service(**{"GET /v1/identity/me": [
        ApiUnavailableError("could not reach the Eggie service (timed out)")]})
    result, opened, path = run(monkeypatch, tmp_path, service, ["login"])
    assert result.exit_code == 1
    assert result.output.strip() == "could not reach the Eggie service (timed out)"
    assert opened == [] and path.exists()


def test_login_hands_the_browser_only_a_web_address(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr("webbrowser.open", seen.append)
    service = Service(**{
        "POST /v1/auth/device/code": [CODE, {**CODE, "verification_uri_complete": "file:///c:/x"}],
        "POST /v1/auth/device/token": [ApiError("expired_token", "late", 400)]})
    outputs = []
    for _ in range(2):
        account = CloudAccount(tmp_path / "account.json", call=service,
                               sleep=lambda seconds: None)
        monkeypatch.setattr(cli, "_cloud_factory",
                            lambda: (account, CloudClient(account, service)))
        outputs.append(runner.invoke(cli.app, ["login"]))
    assert seen == [URL]
    assert outputs[1].exit_code == 1 and "not a web address" in outputs[1].output
    assert service.calls.count("POST /v1/auth/device/token") == 1


def test_kitchens_lists_name_status_owner_and_title(monkeypatch, tmp_path):
    signed_in_file(tmp_path / "account.json")
    service = Service(**{"GET /v1/instances": [[
        {"id": "1", "name": "shop", "display_name": "My  shop\n\x1b]0;x\x07kitchen\u202e", "status": "running",
         "is_owner": True},
        {"id": "2", "name": "team-blog", "display_name": "", "status": "stopped",
         "is_owner": False}]]})
    result, _, _ = run(monkeypatch, tmp_path, service, ["kitchens"])
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "NAME       STATUS   OWNER  TITLE",
        "shop       running  you    My shop ]0;xkitchen",
        "team-blog  stopped  other",
    ]


def test_kitchens_with_none_says_so(monkeypatch, tmp_path):
    signed_in_file(tmp_path / "account.json")
    result, _, _ = run(monkeypatch, tmp_path, Service(**{"GET /v1/instances": [[]]}), ["kitchens"])
    assert result.exit_code == 0
    assert result.output.strip() == "No kitchens on this account."


def test_kitchens_signed_out_names_the_login_command(monkeypatch, tmp_path):
    result, _, _ = run(monkeypatch, tmp_path, Service(), ["kitchens"])
    assert result.exit_code == 1
    assert "eggie login" in result.output
