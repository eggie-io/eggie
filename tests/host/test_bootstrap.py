import base64
import os
import re
import subprocess

import pytest

from host.core import constants
from host.core.bootstrap import BootstrapError, bootstrap
from host.core.provider import Completed


class FakeProvider:
    """Guest stand-in. A successful installer run writes the marker, as
    runtime/install/install.sh does on its last line."""

    def __init__(self, *, installed=False, fail=False, stderr="", writes_marker=True,
                 code=1):
        self.execs = []
        self.installed = installed
        self._fail = fail
        self._stderr = stderr
        self._code = code
        self._writes_marker = writes_marker

    def exec(self, argv, *, root=False):
        self.execs.append((argv, root))
        if argv[:2] == ["test", "-s"]:
            return Completed(0 if self.installed else 1, "", "")
        if self._fail:
            return Completed(self._code, "", self._stderr)
        if self._writes_marker:
            self.installed = True
        return Completed(0, "", "")

    def installer_runs(self):
        return [(argv, root) for argv, root in self.execs if argv[:2] != ["test", "-s"]]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("EGGIE_RUNTIME_URL", "EGGIE_RUNTIME_REF"):
        monkeypatch.delenv(name, raising=False)


def _command(provider) -> str:
    (run,) = provider.installer_runs()
    argv, _root = run
    assert argv[:2] == ["bash", "-lc"]
    return argv[2]


def _stub(command: str) -> str:
    return base64.b64decode(re.search(r"echo (\S+) \| base64 -d", command)[1]).decode()


def test_an_installed_runtime_is_left_alone():
    p = FakeProvider(installed=True)
    bootstrap(p)
    assert p.installer_runs() == []
    assert any(constants.RUNTIME_MARKER in argv for argv, _ in p.execs)


def test_a_missing_runtime_runs_the_default_entrypoint_as_root():
    p = FakeProvider()
    bootstrap(p)
    (run,) = p.installer_runs()
    assert run[1] is True, "the installer needs root"
    assert _command(p).rstrip().endswith(constants.RUNTIME_URL)


def test_the_entrypoint_can_be_pointed_elsewhere_from_the_environment(monkeypatch):
    monkeypatch.setenv("EGGIE_RUNTIME_URL", "https://example.invalid/branch/get.sh")
    p = FakeProvider()
    bootstrap(p)
    assert _command(p).rstrip().endswith("https://example.invalid/branch/get.sh")
    assert constants.RUNTIME_URL not in _command(p)


def test_a_ref_reaches_the_guest_only_when_one_is_set(monkeypatch):
    p = FakeProvider()
    bootstrap(p)
    assert "EGGIE_RUNTIME_REF" not in _command(p)

    monkeypatch.setenv("EGGIE_RUNTIME_REF", "feature/runtime-work")
    p = FakeProvider()
    bootstrap(p)
    assert "EGGIE_RUNTIME_REF=feature/runtime-work" in _command(p)


def test_repair_reinstalls_an_installed_runtime_and_tells_the_installer_so():
    plain = FakeProvider()
    bootstrap(plain)
    assert "EGGIE_RUNTIME_REPAIR" not in _command(plain)

    p = FakeProvider(installed=True)
    bootstrap(p, repair=True)
    assert "EGGIE_RUNTIME_REPAIR=1" in _command(p)


def test_a_failing_installer_raises_with_the_guests_own_error():
    p = FakeProvider(fail=True, stderr="E: Unable to locate package docker-ce")
    with pytest.raises(BootstrapError) as excinfo:
        bootstrap(p)
    assert "docker-ce" in str(excinfo.value)


def test_terminal_escapes_in_the_guests_error_are_stripped():
    # npx's spinner and colours reach stderr; the wizard's log box and a
    # pasted bug report would otherwise carry them as literal noise.
    stderr = ("\x1b[?25l\u2502\n\u25d2  Cloning\x1b[1G\x1b[J\u25a0  Failed to clone\n"
              "\x1b[38;5;250mAuthentication failed\x1b[0m\n\x1b[?25h")
    with pytest.raises(BootstrapError) as excinfo:
        bootstrap(FakeProvider(fail=True, stderr=stderr))
    message = str(excinfo.value)
    assert "\x1b" not in message
    assert "Authentication failed" in message


def test_an_installer_that_exits_zero_without_the_marker_is_a_failure():
    with pytest.raises(BootstrapError, match="runtime.version"):
        bootstrap(FakeProvider(writes_marker=False))


def test_a_value_that_would_be_re_split_on_the_guest_command_line_is_refused(monkeypatch):
    # The command crosses wsl.exe or ssh as one argument; a space or quote in
    # it would be parsed as shell by the guest.
    monkeypatch.setenv("EGGIE_RUNTIME_REF", "main; rm -rf /")
    p = FakeProvider()
    with pytest.raises(BootstrapError, match="EGGIE_RUNTIME_REF"):
        bootstrap(p)
    assert p.installer_runs() == []


def _fake_curl(tmp_path, body: str):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text("#!/bin/sh\n" + body)
    curl.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _run_stub(tmp_path, env):
    p = FakeProvider()
    bootstrap(p)
    stub = tmp_path / "stub.sh"
    stub.write_text(_stub(_command(p)))
    return subprocess.run(["bash", str(stub), "https://example.invalid/get.sh"],
                          env=env, capture_output=True, text=True)


def test_the_stub_runs_the_script_it_downloaded(tmp_path):
    env = _fake_curl(tmp_path, "echo 'echo runtime-ran'\n")
    result = _run_stub(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "runtime-ran"


@pytest.mark.parametrize("curl_code, exit_code", [
    (6, constants.BOOTSTRAP_NETWORK_EXIT),
    (22, 1),  # an HTTP error: the site answered, so nothing is blocked
])
def test_a_broken_download_runs_nothing_and_says_so(tmp_path, curl_code, exit_code):
    # Piping curl straight into bash would execute whatever arrived before the
    # connection dropped.
    env = _fake_curl(tmp_path, f"echo 'echo half-a-script'\nexit {curl_code}\n")
    result = _run_stub(tmp_path, env)
    assert "could not download" in result.stderr
    assert "half-a-script" not in result.stdout
    assert result.returncode == exit_code


def test_every_run_tells_the_installer_which_apis_this_host_speaks():
    p = FakeProvider()
    bootstrap(p)
    expected = ",".join(str(n) for n in sorted(constants.SUPPORTED_API))
    assert f"EGGIE_RUNTIME_API={expected}" in _command(p)
    assert "EGGIE_RUNTIME_UPDATE" not in _command(p)


def test_an_update_runs_on_an_installed_runtime_in_update_mode():
    p = FakeProvider(installed=True)
    bootstrap(p, update=True)
    assert "EGGIE_RUNTIME_UPDATE=1" in _command(p)


def test_the_stub_hands_get_sh_the_url_it_came_from(tmp_path):
    env = _fake_curl(tmp_path, "echo 'echo \"from=$EGGIE_RUNTIME_URL\"'\n")
    result = _run_stub(tmp_path, env)
    assert result.stdout.strip() == "from=https://example.invalid/get.sh"


def test_bootstrap_failures_carry_catalogued_codes():
    codes = {}
    for name, call in (
            ("bootstrap_failed", lambda: bootstrap(FakeProvider(fail=True))),
            ("bootstrap_no_network", lambda: bootstrap(
                FakeProvider(fail=True, code=constants.BOOTSTRAP_NETWORK_EXIT))),
            ("bootstrap_incomplete", lambda: bootstrap(FakeProvider(writes_marker=False))),
            ("bootstrap_bad_source", lambda: bootstrap(FakeProvider(), source="a b"))):
        with pytest.raises(BootstrapError) as e:
            call()
        codes[name] = e.value.code
    assert all(k == v for k, v in codes.items())


@pytest.fixture
def dev_candidate(monkeypatch):
    monkeypatch.setattr(constants, "APP_RUNTIME_REF", "dev")


def test_a_dev_candidate_sets_a_new_vm_up_with_devs_runtime_and_says_an_app_did(dev_candidate):
    p = FakeProvider()
    bootstrap(p)
    command = _command(p)
    assert "EGGIE_RUNTIME_REF=dev " in command and "EGGIE_RUNTIME_BY_APP=1" in command
    assert command.endswith("/eggie-io/eggie/dev/runtime/install/get.sh")


def test_a_ref_named_by_hand_beats_the_candidates_own(dev_candidate, monkeypatch):
    monkeypatch.setenv("EGGIE_RUNTIME_REF", "runtime-v0.4.0")
    p = FakeProvider()
    bootstrap(p)
    command = _command(p)
    assert "EGGIE_RUNTIME_REF=runtime-v0.4.0" in command
    assert "EGGIE_RUNTIME_BY_APP" not in command
    assert command.endswith(constants.RUNTIME_URL)


def test_a_candidates_repair_keeps_the_runtime_that_is_there(dev_candidate):
    p = FakeProvider(installed=True)
    bootstrap(p, repair=True)
    assert "EGGIE_RUNTIME_REF" not in _command(p)
    assert _command(p).endswith(constants.RUNTIME_URL)
