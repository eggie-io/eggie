"""The bridge's answer to "what should I draw".

Routing is view.screen_for; this checks the bridge feeds it the probe.
"""
from __future__ import annotations

import pytest

from host.core.install import InstallState
from host.core.status import Readiness
from host.desktop.api import DesktopApi

READY = Readiness(vm_exists=True, vm_reachable=True,
                  runtime_version="runtime-v0.1.0", api_version=1)


class FakeProvider:
    pass


def _api(tmp_path, readiness):
    state = InstallState(tmp_path / "install-state.json")
    return DesktopApi(FakeProvider(), state, push=lambda event: None,
                      probe_fn=lambda provider: readiness)


def test_a_virgin_machine_with_no_account_kitchens_asks_where(tmp_path):
    assert _api(tmp_path, Readiness()).home()["screen"] == "where"


def test_a_machine_with_a_vm_goes_home(tmp_path):
    assert _api(tmp_path, READY).home()["screen"] == "home"


def test_home_carries_the_versions_the_odds_and_ends_row_shows(tmp_path):
    from host.core import constants
    home = _api(tmp_path, READY).home()
    assert home["app_version"] == constants.APP_VERSION
    assert home["runtime_version"] == "runtime-v0.1.0"


def test_home_passes_the_probe_problem_through_for_the_log(tmp_path):
    readiness = Readiness(vm_exists=True, vm_reachable=True,
                          runtime_version="runtime-v0.1.0",
                          problem="connection refused")
    home = _api(tmp_path, readiness).home()
    assert home["route"] == "unreachable"
    assert home["problem"] == "connection refused"


def test_home_reports_resumed_false_by_default(tmp_path):
    assert _api(tmp_path, READY).home()["resumed"] is False


def test_home_reports_resumed_when_the_bridge_was_relaunched(tmp_path):
    # __main__.run() sets this attribute after a RunOnce relaunch; home()
    # only needs to read it back.
    api = _api(tmp_path, READY)
    api.resumed = True
    assert api.home()["resumed"] is True


def test_the_resume_flag_is_consumed_by_the_first_home_call(tmp_path):
    """RunOnce relaunches with --resume after a restart and the first screen
    starts the install. If the flag survived, every later refresh would start
    it again -- and most steps are always_run, so that is an endless
    re-install the user cannot escape."""
    api = _api(tmp_path, READY)
    api.resumed = True
    assert api.home()["resumed"] is True
    assert api.home()["resumed"] is False


class RecordingProvider:
    def __init__(self):
        self.execs = []

    def exec(self, argv, *, root=False):
        from host.core.provider import Completed

        self.execs.append(argv)
        return Completed(0, "", "")


def test_home_declares_the_hosts_apis_once_the_vm_answers(tmp_path):
    from host.core import constants

    provider = RecordingProvider()
    api = DesktopApi(provider, InstallState(tmp_path / "s.json"), push=lambda e: None,
                     probe_fn=lambda p: READY)
    api.home()
    api.home()
    writes = [a for a in provider.execs if constants.HOST_JSON in a[-1]]
    assert len(writes) == 1, "once per session is enough"


def test_home_never_declares_to_a_vm_that_is_not_answering(tmp_path):
    provider = RecordingProvider()
    api = DesktopApi(provider, InstallState(tmp_path / "s.json"), push=lambda e: None,
                     probe_fn=lambda p: Readiness(vm_exists=True))
    api.home()
    assert provider.execs == []


def _local(home):
    card = next(c for c in home["home"]["cards"] if c["kind"] == "local")
    return card["state"], card["repair"], card["repair_message"]


OLD_API = Readiness(vm_exists=True, vm_reachable=True,
                    runtime_version="runtime-v0.1.0", api_version=0)


def test_a_runtime_update_is_started_once_per_launch_and_then_shows_why_it_failed(
        tmp_path, monkeypatch):
    """Both halves live in the bridge now, not the page: a second launch-time
    start would loop on an update that "succeeds" without fixing the API,
    and the failed screen needs the job's own error because the probe's
    problem is empty when the runtime answers but speaks an old API."""
    def failing_update(provider):
        raise RuntimeError("ghcr timed out")

    monkeypatch.setattr("host.core.install.connect_with_updates", failing_update)
    api = _api(tmp_path, OLD_API)
    assert api.home()["action"] == "start_runtime_update"
    api.start_runtime_update()
    api.jobs.join(timeout=5)
    again = api.home()
    assert (again["screen"], again["action"]) == ("home", "")
    assert _local(again) == ("failed", "runtime-update:failed", "ghcr timed out")


def test_a_retry_that_runs_clean_does_not_show_the_earlier_attempts_error(tmp_path, monkeypatch):
    """The job can finish without raising and still leave an old API behind;
    the failed screen must then show the probe's sentence, not last time's."""
    def failing_update(provider):
        raise RuntimeError("ghcr timed out")

    monkeypatch.setattr("host.core.install.connect_with_updates", failing_update)
    api = _api(tmp_path, OLD_API)
    api.start_runtime_update(); api.jobs.join(timeout=5)
    assert _local(api.home())[2] == "ghcr timed out"
    monkeypatch.setattr("host.core.install.connect_with_updates", lambda provider: None)
    api.start_runtime_update(); api.jobs.join(timeout=5)
    assert _local(api.home())[2] == ""


def test_a_candidate_whose_move_fails_opens_home_with_the_vm_running(tmp_path, monkeypatch):
    from host.core import constants
    from host.core.provider import Completed

    class Offline:
        """The VM answers; nothing can be downloaded into it."""

        def exec(self, argv, *, root=False):
            if argv[0] == "cat":
                return Completed(0, "runtime-v0.1.0\n", "")
            return Completed(75 if "get.sh" in argv[-1] else 0, "", "no network")

    monkeypatch.setattr(constants, "APP_RUNTIME_REF", "dev")
    monkeypatch.delenv("EGGIE_RUNTIME_REF", raising=False)
    connected = []
    monkeypatch.setattr("host.core.install.connect_with_updates", connected.append)
    pushed = []
    api = DesktopApi(Offline(), InstallState(tmp_path / "s.json"), push=pushed.append,
                     probe_fn=lambda p: READY)
    assert api.home()["action"] == "start_runtime_update"
    api.start_runtime_update()
    api.jobs.join(timeout=5)
    assert len(connected) == 1, "the VM is still checked after a failed move"
    assert pushed[-1]["type"] == "done"
    again = api.home()
    assert (again["screen"], again["action"]) == ("home", "")
    assert _local(again)[0] == "running"


def test_a_public_app_takes_back_only_a_vm_a_candidate_moved(tmp_path):
    on_dev = Readiness(vm_exists=True, vm_reachable=True, runtime_version="dev", api_version=1)
    by_app = Readiness(vm_exists=True, vm_reachable=True, runtime_version="dev", api_version=1,
                       runtime_by_app="dev")
    assert _api(tmp_path, on_dev).home()["action"] == ""
    assert _api(tmp_path, by_app).home()["action"] == "start_runtime_update"


def test_an_update_refused_by_a_busy_registry_is_still_owed(tmp_path):
    import threading

    from host.desktop.jobs import JobBusy

    release = threading.Event()
    api = _api(tmp_path, OLD_API)
    api.jobs.start("vm", lambda emit: release.wait(5) and {"type": "done"})
    try:
        with pytest.raises(JobBusy):
            api.start_runtime_update()
        assert api.home()["action"] == "start_runtime_update"
    finally:
        release.set()
        api.jobs.join(timeout=5)


class Kitchens:
    def __init__(self, rows):
        self.rows = rows

    def instances(self):
        return self.rows


class SignedIn:
    signed_in = True
    pending = None
    email = "a@b.c"


def test_open_cloud_console_uses_the_switcher_page(tmp_path, monkeypatch):
    # Not owned on purpose: the switcher page opens an org kitchen too.
    monkeypatch.delenv("EGGIE_WEB_APP_URL", raising=False)
    opened = []
    monkeypatch.setattr("host.desktop.api.base.webbrowser.open", opened.append)
    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"), push=lambda e: None,
                     probe_fn=lambda p: READY,
                     cloud=(SignedIn(), Kitchens([{"id": "k1", "is_owner": False,
                                                   "status": "running",
                                                   "console_hostname": "ihor.eggie.io"}])))
    api.load_kitchens()
    assert api.open_cloud_console("k1") == {"ok": True}
    assert api.open_cloud_console("gone") == {"ok": False}
    assert opened == ["https://app.eggie.io/kitchens/open?host=ihor.eggie.io"]
