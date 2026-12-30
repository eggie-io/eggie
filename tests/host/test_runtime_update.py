import base64
import json
import re
from pathlib import Path

import pytest

from host.core import constants
from host.core.install import update_runtime
from host.core.provider import Completed
from host.core.runtime_update import declare_supported, follow_app, move_for


class FakeProvider:
    def __init__(self, ok=True):
        self.execs = []
        self._ok = ok

    def exec(self, argv, *, root=False):
        self.execs.append((argv, root))
        return Completed(0 if self._ok else 1, "", "")


def test_the_host_writes_its_supported_apis_where_the_boot_update_reads_them():
    p = FakeProvider()
    assert declare_supported(p) is True
    ((argv, root),) = p.execs
    assert root is True
    command = argv[2]
    written = json.loads(base64.b64decode(re.search(r"echo (\S+) \| base64 -d", command)[1]))
    assert written == {"supported_api": sorted(constants.SUPPORTED_API)}
    assert command.rstrip().endswith(constants.HOST_JSON)


def test_a_failed_write_is_reported_not_raised():
    assert declare_supported(FakeProvider(ok=False)) is False


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("EGGIE_RUNTIME_URL", "EGGIE_RUNTIME_REF"):
        monkeypatch.delenv(name, raising=False)


RELEASE = "runtime-v0.4.0"
NEWEST = ""


@pytest.mark.parametrize(("app_brings", "installed", "by_app", "move"), [
    # A candidate built from dev.
    ("dev", RELEASE, "", "dev"),
    ("dev", RELEASE, "dev", "dev"),      # an earlier move did not finish
    ("dev", "dev", "dev", None),
    ("dev", "dev", "", None),
    ("dev", "feature-x", "", None),
    # A public release, or a candidate built from main.
    ("", RELEASE, "", None),
    ("", RELEASE, "dev", None),
    ("", "dev", "dev", NEWEST),
    ("", "dev", "", None),               # put there by hand
    ("", "local", "dev", None),          # scripts/dev.sh took the VM over
    ("", "", "dev", None),
])
def test_which_runtime_the_app_moves_the_vm_to(monkeypatch, app_brings, installed, by_app, move):
    monkeypatch.setattr(constants, "APP_RUNTIME_REF", app_brings)
    assert move_for(installed, by_app) == move


@pytest.mark.parametrize(("app_brings", "installed", "by_app"),
                         [("dev", RELEASE, ""), ("", "dev", "dev")])
def test_a_ref_named_by_hand_stops_every_move(monkeypatch, app_brings, installed, by_app):
    monkeypatch.setattr(constants, "APP_RUNTIME_REF", app_brings)
    monkeypatch.setenv("EGGIE_RUNTIME_REF", "feature-x")
    assert move_for(installed, by_app) is None


class Vm:
    """A VM with an installed runtime, whose installer can fail."""

    def __init__(self, installed, by_app="", *, fails=False):
        self._files = {constants.RUNTIME_MARKER: installed, constants.RUNTIME_BY_APP: by_app}
        self._fails = fails
        self.installs = []

    def exec(self, argv, *, root=False):
        if argv[0] == "cat":
            text = self._files[argv[1]]
            return Completed(0, text + "\n", "") if text else Completed(1, "", "No such file")
        if argv[0] == "test":
            return Completed(0, "", "")
        self.installs.append(argv[-1])
        return Completed(75, "", "could not reach github.com") if self._fails else Completed(0, "", "")


def test_a_dev_candidate_moves_a_released_vm_in_update_mode(monkeypatch):
    monkeypatch.setattr(constants, "APP_RUNTIME_REF", "dev")
    vm = Vm(RELEASE)
    follow_app(vm)
    (command,) = vm.installs
    for part in ("EGGIE_RUNTIME_UPDATE=1", "EGGIE_RUNTIME_REF=dev", "EGGIE_RUNTIME_BY_APP=1"):
        assert part in command.split()


def test_a_public_app_takes_a_candidates_vm_back_to_the_newest_release():
    vm = Vm("dev", "dev")
    follow_app(vm)
    (command,) = vm.installs
    assert "EGGIE_RUNTIME_UPDATE=1" in command
    assert "EGGIE_RUNTIME_REF" not in command and "EGGIE_RUNTIME_BY_APP" not in command
    assert command.endswith(constants.RUNTIME_URL)


@pytest.mark.parametrize("installed", [RELEASE, "dev"])
def test_a_public_app_leaves_every_other_vm_alone(installed):
    vm = Vm(installed)
    follow_app(vm)
    assert vm.installs == []


def test_a_failed_move_is_logged_and_does_not_stop_the_app(caplog):
    follow_app(Vm("dev", "dev", fails=True))
    assert "could not reach github.com" in caplog.text


@pytest.mark.parametrize(("installed", "ref"), [
    ("dev", "EGGIE_RUNTIME_REF=dev"), (RELEASE, None),
    ("local", None),  # nothing to download under that name
])
def test_an_api_update_keeps_a_vm_on_dev_and_moves_any_other_to_a_release(monkeypatch, installed, ref):
    monkeypatch.setattr("host.client.ApiClient.for_provider", lambda provider: None)
    vm = Vm(installed)
    update_runtime(vm)
    (command,) = vm.installs
    named = [part for part in command.split() if part.startswith("EGGIE_RUNTIME_REF")]
    assert named == ([ref] if ref else [])
    assert "EGGIE_RUNTIME_BY_APP" not in command


@pytest.mark.parametrize("script", ["dev.sh", "dev-windows.ps1"])
@pytest.mark.parametrize("installed", ["local", "dev"])
def test_the_dev_scripts_release_flag_goes_to_a_release_from_any_runtime(monkeypatch, script, installed):
    source = (Path(__file__).resolve().parents[2] / "scripts" / script).read_text(encoding="utf-8")
    (code,) = [c for c in re.findall(r"-c '([^']*)'", source) if "print(" not in c]
    vm = Vm(installed)
    monkeypatch.setattr("host.providers.get_provider", lambda: vm)
    monkeypatch.setattr("host.client.ApiClient.for_provider", lambda provider: None)
    exec(code, {})
    (command,) = vm.installs
    assert "EGGIE_RUNTIME_UPDATE=1" in command and "EGGIE_RUNTIME_REF" not in command
