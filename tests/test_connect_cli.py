import re

import pytest
from typer.testing import CliRunner

import host.cli as cli
from host.core.connect.flow import Line

runner = CliRunner()


class FakeConnector:
    def __init__(self, lines):
        self.lines = lines
        self.calls = []

    def connect(self, agents, instances, local):
        self.calls.append(("connect", agents, instances, local))
        return self.lines

    def remove(self, agents, instances, local):
        self.calls.append(("remove", agents, instances, local))
        return self.lines


def run(monkeypatch, fake, argv):
    monkeypatch.setattr(cli, "_connector_factory", lambda say: fake)
    return runner.invoke(cli.app, ["connect", *argv])


def test_connect_exits_1_when_any_line_fails(monkeypatch):
    fake = FakeConnector([Line("Shop", "Claude Code", True, "connected"),
                          Line("Shop", "Codex", False, "sign-in did not finish")])
    result = run(monkeypatch, fake, [])
    assert result.exit_code == 1
    assert "✓ Shop · Claude Code: connected" in result.output
    assert "✗ Shop · Codex: sign-in did not finish" in result.output


@pytest.mark.parametrize("argv, call", [
    ([], ("connect", {"claude", "codex"}, None, True)),
    (["--local"], ("connect", {"claude", "codex"}, [], True)),
    (["--kitchen", "a", "--kitchen", "b", "--codex"], ("connect", {"codex"}, ["a", "b"], False)),
    (["--kitchen", "a", "--local", "--claude"], ("connect", {"claude"}, ["a"], True)),
    (["--remove"], ("remove", {"claude", "codex"}, None, True)),
])
def test_selectors_reach_the_connector(monkeypatch, argv, call):
    fake = FakeConnector([Line("Shop", None, True, "ok")])
    result = run(monkeypatch, fake, argv)
    assert result.exit_code == 0, result.output
    assert fake.calls == [call]


def test_a_skipped_kitchen_is_neither_tick_nor_cross(monkeypatch):
    fake = FakeConnector([Line("Cold", None, True, "Skipped: stopped", neutral=True)])
    result = run(monkeypatch, fake, [])
    assert result.exit_code == 0
    assert "\u2013 Cold: Skipped: stopped" in result.output


class FakeVm:
    guide_os = "windows"

    def __init__(self, exists=True):
        self._exists = exists

    def exists(self):
        return self._exists


def run_agent(monkeypatch, fake, argv, vm=None):
    monkeypatch.setattr(cli, "_connector_factory", lambda say: fake)
    monkeypatch.setattr(cli, "_provider_factory", lambda: vm or FakeVm())
    return runner.invoke(cli.app, ["agent", "connect", *argv])


@pytest.mark.parametrize("argv,call", [
    (["claude"], ("connect", {"claude"}, [], True)),
    (["CODEX"], ("connect", {"codex"}, [], True)),
    # Cursor has no entry of its own: access only.
    (["cursor"], ("connect", set(), [], True)),
    (["cursor", "--kitchen", "shop"], ("connect", set(), ["shop"], False)),
    (["codex", "--kitchen", "shop", "--remove"], ("remove", {"codex"}, ["shop"], False)),
])
def test_agent_connect_reaches_the_connector(monkeypatch, argv, call):
    fake = FakeConnector([Line("Shop", None, True, "ssh eggie-shop works", alias="eggie-shop")])
    result = run_agent(monkeypatch, fake, argv)
    assert result.exit_code == 0, result.output
    assert fake.calls == [call]


def test_agent_connect_refuses_an_unknown_agent(monkeypatch):
    fake = FakeConnector([])
    result = run_agent(monkeypatch, fake, ["copilot"])
    assert result.exit_code == 2
    assert "claude, codex, cursor" in result.output
    assert fake.calls == []


def test_agent_connect_says_to_set_up_first_when_there_is_no_vm(monkeypatch):
    fake = FakeConnector([])
    result = run_agent(monkeypatch, fake, ["claude"], vm=FakeVm(exists=False))
    assert result.exit_code == 1
    assert "eggie setup --headless" in result.output
    assert fake.calls == []


def test_agent_connect_prints_no_steps_after_a_failure(monkeypatch):
    fake = FakeConnector([Line("Shop", None, False, "No kitchen with this name on your account")])
    result = run_agent(monkeypatch, fake, ["cursor", "--kitchen", "shop"])
    assert result.exit_code == 1
    assert "✗ Shop: No kitchen with this name" in result.output
    assert "Connected." not in result.output


def test_agent_connect_fills_the_guide_with_the_kitchen_it_reached(monkeypatch):
    asked = []
    monkeypatch.setattr(cli, "_guide_factory",
                        lambda *args: asked.append(args) or ["Open Cursor: sign in."])
    fake = FakeConnector([Line("My Shop", None, True, "ssh eggie-shop works", alias="eggie-shop")])
    result = run_agent(monkeypatch, fake, ["cursor", "--kitchen", "shop"])
    assert asked == [("cursor", "cloud", "eggie-shop", "My Shop")]
    assert "1. Open Cursor: sign in." in result.output


@pytest.mark.parametrize("name", ["claude", "codex", "cursor"])
@pytest.mark.parametrize("guide_os", ["windows", "mac"])
@pytest.mark.parametrize("kind", ["local", "cloud"])
def test_every_agent_has_plain_text_steps_from_the_apps_guide(monkeypatch, name, guide_os, kind):
    vm = FakeVm()
    vm.guide_os = guide_os
    monkeypatch.setattr(cli, "_provider_factory", lambda: vm)
    steps = cli._default_guide(name, kind, "eggie-shop", "My Shop")
    assert steps
    for step in steps:
        # Claude Code's guide names its "</>" button, so "<" alone is fine.
        assert not re.search(r"</?[a-z]", step) and "{" not in step and "&lt;" not in step
        assert "  " not in step
