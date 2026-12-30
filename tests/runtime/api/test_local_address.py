"""Which of a local project's two addresses Eggie shows."""
from __future__ import annotations

import base64

import pytest

from tests.runtime.api.conftest import _create, _make_env, _run_to_completion, _write_compose

USUAL = "http://blog.test.local:41080"
NO_DNS = "http://blog.localhost:41080"


class Names:
    """The computer's DNS: one scripted answer per lookup, the last one repeating."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def __call__(self, name):
        self.asked.append(name)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


REFUSED = OSError("Name or service not known")


@pytest.fixture
def local(tmp_path):
    """A VM with one project, `blog`, on the DNS a test scripts."""
    open_envs = []

    def make(*answers, **overrides):
        names = Names(*answers)
        gen = _make_env(tmp_path, lookup=names, sleep=lambda _s: None, **overrides)
        env = next(gen)
        open_envs.append(gen)
        env.names = names
        env.address = env.app.state.services.local_address
        if not (env.config.projects_root / "blog").exists():
            _write_compose(env, "blog")
            _create(env)
        return env

    yield make
    for gen in open_envs:
        next(gen, None)


def urls(env):
    return env.client.get("/projects/blog").json()["urls"]


def test_a_name_that_resolves_to_this_computer_keeps_the_usual_address(local):
    env = local("127.0.0.1")
    env.address.check()
    assert env.names.asked[0].endswith(".test.local")
    assert env.client.get("/local-address").json() == {"mode": "auto", "in_use": "dns"}
    assert urls(env) == [USUAL]


def test_a_refused_name_switches_every_shown_address_and_back_once_it_resolves(local):
    env = local(REFUSED)
    env.address.check()
    assert env.client.get("/local-address").json() == {"mode": "auto", "in_use": "localhost"}
    project = env.client.get("/projects/blog").json()
    assert project["urls"] == [NO_DNS]
    assert [w["url"] for w in project["web"]] == [NO_DNS]

    env.names.answers = ["127.0.0.1"]
    env.address.check()
    assert urls(env) == [USUAL]


def test_a_block_page_address_counts_as_refused(local):
    env = local("0.0.0.0")
    env.address.check()
    assert urls(env) == [NO_DNS]


def test_one_lost_lookup_does_not_switch_the_address(local):
    env = local(REFUSED, "127.0.0.1")
    env.address.check()
    assert urls(env) == [USUAL]


def test_always_wins_over_a_working_name_and_outlives_a_restart(local):
    env = local("127.0.0.1")
    answer = env.client.put("/local-address", json={"mode": "always"})
    assert answer.json() == {"mode": "always", "in_use": "localhost"}
    assert urls(env) == [NO_DNS]

    again = local("127.0.0.1")
    again.address.check()
    assert urls(again) == [NO_DNS]
    again.client.put("/local-address", json={"mode": "auto"})
    assert urls(again) == [USUAL]


def test_an_unknown_mode_is_refused(local):
    env = local("127.0.0.1")
    assert env.client.put("/local-address", json={"mode": "never"}).status_code in (400, 422)
    assert env.client.get("/local-address").json()["mode"] == "auto"


def test_the_service_still_gets_the_usual_hostname_for_a_public_address(local):
    # The console matches a public address to its project row by local_url.
    env = local(REFUSED)
    env.address.check()
    [host] = env.app.state.services.loader.public_hosts("blog")
    assert host["hostname"] == "blog.test.local"
    assert host["local_url"] == urls(env)[0]


def written_overlay(env):
    [argv] = [a for a in env.runner.calls if a[0] == "bash" and "overlay.yml" in a[-1]]
    return base64.b64decode(argv[-1].split("echo ")[1].split(" ")[0]).decode()


def test_a_local_project_answers_on_both_hosts(local):
    env = local("127.0.0.1")
    _run_to_completion(env, env.client.post("/projects/blog/up"))
    assert "Host(`blog.test.local`) || Host(`blog.localhost`)" in written_overlay(env)


def test_a_site_has_one_address_and_no_choice(local):
    env = local(REFUSED, site_host="foo.eggie.io")
    assert env.address is None
    assert env.client.get("/local-address").status_code == 404
    _run_to_completion(env, env.client.post("/projects/blog/up"))
    assert "blog.localhost" not in written_overlay(env)
