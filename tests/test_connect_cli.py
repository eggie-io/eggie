import io
import re
import sys

import pytest
from typer.testing import CliRunner

import host.cli as cli
from host.core.connect.flow import LOCAL, Line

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


class FakeVm:
    guide_os = "windows"

    def __init__(self, exists=True):
        self._exists = exists

    def exists(self):
        return self._exists


def run(monkeypatch, fake, argv, vm=None):
    monkeypatch.setattr(cli, "_connector_factory", lambda say: fake)
    monkeypatch.setattr(cli, "_provider_factory", lambda: vm or FakeVm())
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
    (["codex", "--kitchen", "a", "--kitchen", "b"], ("connect", {"codex"}, ["a", "b"], False)),
    (["claude", "--kitchen", "a", "--local"], ("connect", {"claude"}, ["a"], True)),
    (["claude"], ("connect", {"claude"}, None, True)),
    # Cursor has no entry of its own: access only.
    (["cursor", "--local"], ("connect", set(), [], True)),
    (["antigravity", "--kitchen", "a"], ("connect", set(), ["a"], False)),
    (["--remove"], ("remove", {"claude", "codex"}, None, True)),
    (["codex", "--kitchen", "shop", "--remove"], ("remove", {"codex"}, ["shop"], False)),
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


def test_the_marks_survive_output_captured_in_a_windows_code_page(monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    monkeypatch.setattr(cli, "_connector_factory",
                        lambda say: FakeConnector([Line("Shop", "Codex", True, "connected")]))
    cli.app(["connect"], standalone_mode=False)
    sys.stdout.flush()
    assert "✓ Shop · Codex: connected" in raw.getvalue().decode("utf-8")


def test_asking_for_the_vm_before_setup_fails_instead_of_reporting_success(monkeypatch):
    fake = FakeConnector([])
    result = run(monkeypatch, fake, ["claude", "--local"], vm=FakeVm(exists=False))
    assert result.exit_code == 1
    assert "not set up on this computer" in result.output
    assert fake.calls == []


@pytest.mark.parametrize("argv, lines, guide", [
    (["cursor", "--kitchen", "shop"],
     [Line("My Shop", None, True, "ssh eggie-shop works", alias="eggie-shop")],
     (cli._Agent.cursor, "cloud", "eggie-shop", "My Shop")),
    # The guides name the VM the way the Codex entry is labelled.
    (["codex", "--local"],
     [Line(LOCAL, None, True, "ssh eggie works", alias="eggie")],
     (cli._Agent.codex, "local", "eggie", LOCAL)),
    # Windows reaches the VM through WSL: no ssh host and no check line.
    (["claude", "--local"], [], (cli._Agent.claude, "local", "", LOCAL)),
])
def test_one_agent_and_one_place_end_with_that_places_guide(monkeypatch, argv, lines, guide):
    asked = []
    monkeypatch.setattr(cli, "_guide_factory",
                        lambda *args: asked.append(args) or ["Open the app: sign in."])
    result = run(monkeypatch, FakeConnector(lines), argv)
    assert asked == [guide]
    assert "1. Open the app: sign in." in result.output


@pytest.mark.parametrize("argv", [
    ["--local"],                                    # no agent named
    ["claude"],                                     # every place
    ["claude", "--kitchen", "a", "--kitchen", "b"],
    ["claude", "--kitchen", "a", "--local"],
    ["claude", "--local", "--remove"],
])
def test_no_guide_without_exactly_one_agent_and_one_place(monkeypatch, argv):
    monkeypatch.setattr(cli, "_guide_factory", lambda *args: pytest.fail("guide asked for"))
    result = run(monkeypatch, FakeConnector([Line("Shop", None, True, "ok")]), argv)
    assert result.exit_code == 0, result.output
    assert "Connected." not in result.output


def test_no_guide_after_a_failure(monkeypatch):
    monkeypatch.setattr(cli, "_guide_factory", lambda *args: pytest.fail("guide asked for"))
    fake = FakeConnector([Line("Shop", None, False, "No kitchen with this name on your account")])
    result = run(monkeypatch, fake, ["cursor", "--kitchen", "shop"])
    assert result.exit_code == 1
    assert "✗ Shop: No kitchen with this name" in result.output


@pytest.mark.parametrize("agent", list(cli._Agent))
@pytest.mark.parametrize("guide_os", ["windows", "mac"])
@pytest.mark.parametrize("kind", ["local", "cloud"])
def test_every_agent_has_plain_text_steps_from_the_apps_guide(monkeypatch, agent, guide_os, kind):
    vm = FakeVm()
    vm.guide_os = guide_os
    monkeypatch.setattr(cli, "_provider_factory", lambda: vm)
    steps = cli._default_guide(agent, kind, "eggie-shop", "My Shop")
    assert steps
    for step in steps:
        # Claude Code's guide names its "</>" button, so "<" alone is fine.
        assert not re.search(r"</?[a-z]", step) and "&lt;" not in step
