from __future__ import annotations

import threading

from host.client import ApiError
from host.core.install import InstallState, Step
from host.core.status import Readiness
from host.desktop.api import DesktopApi
from host.desktop.settings import Settings

EXE = r"C:\Eggie\eggie-app.exe"


class FakeDesktop:
    def __init__(self):
        self.autostart = {}

    def autostart_enabled(self, exe):
        return self.autostart.get(exe, False)

    def set_autostart(self, on, exe):
        self.autostart[exe] = on


class FakeProvider:
    def take_setup_telemetry(self): return {}

    def __init__(self, running=True, stop_error=None):
        self.stops = 0
        self._running, self._stop_error = running, stop_error

    def running(self):
        return self._running

    def stop(self):
        self.stops += 1
        if self._stop_error:
            raise self._stop_error


def _api(tmp_path, provider=None, *, desktop=None, exe=EXE, steps=None, quits=None, **kwargs):
    return DesktopApi(provider or FakeProvider(), InstallState(tmp_path / "state.json"),
                      push=lambda e: None, probe_fn=lambda p: Readiness(),
                      desktop=desktop or FakeDesktop(),
                      steps_factory=lambda: steps or [Step("preflight", lambda: None)],
                      settings=Settings(tmp_path / "settings.json"), autostart_exe=exe,
                      quit_app=(lambda: quits.append(True)) if quits is not None else lambda: None,
                      **kwargs)


def test_settings_read_the_real_state(tmp_path):
    desktop = FakeDesktop()
    api = _api(tmp_path, desktop=desktop)
    settings = api.get_settings()
    assert (settings["autostart"], settings["autostart_available"]) == (False, True)
    desktop.autostart[EXE] = True     # turned on outside Eggie
    assert api.get_settings()["autostart"] is True


def test_a_source_checkout_cannot_register_itself(tmp_path):
    api = _api(tmp_path, exe=None)
    settings = api.get_settings()
    assert (settings["autostart"], settings["autostart_available"]) == (False, False)
    assert api.set_autostart(True)["ok"] is False


def test_set_autostart_reports_a_refusal_as_text(tmp_path):
    class Refusing(FakeDesktop):
        def set_autostart(self, on, exe):
            raise RuntimeError("macOS refused to add Eggie to Login Items")
    result = _api(tmp_path, desktop=Refusing()).set_autostart(True)
    assert result == {"ok": False, "error": "macOS refused to add Eggie to Login Items"}


def test_the_first_successful_install_turns_autostart_on(tmp_path):
    desktop = FakeDesktop()
    api = _api(tmp_path, desktop=desktop)
    api.start_install()
    api.jobs.join(timeout=5)
    assert desktop.autostart == {EXE: True}


def test_a_second_successful_install_does_not_turn_autostart_back_on(tmp_path):
    desktop = FakeDesktop()
    api = _api(tmp_path, desktop=desktop)
    api.start_install(); api.jobs.join(timeout=5)
    api.set_autostart(False)
    InstallState(tmp_path / "state.json").clear()      # reset / repair path
    api.start_install(); api.jobs.join(timeout=5)
    assert desktop.autostart == {EXE: False}


def test_a_failed_install_does_not_turn_autostart_on(tmp_path):
    def boom():
        raise RuntimeError("download failed")
    desktop = FakeDesktop()
    api = _api(tmp_path, desktop=desktop, steps=[Step("fetch_image", boom)])
    api.start_install(); api.jobs.join(timeout=5)
    assert desktop.autostart == {}


def test_quit_stops_a_running_vm_then_exits(tmp_path):
    provider, quits = FakeProvider(), []
    api = _api(tmp_path, provider, quits=quits)
    assert api.quit(False) == {"quitting": True}
    api._quit_thread.join(timeout=5)
    assert provider.stops == 1 and quits == [True]


def test_quit_leaves_a_stopped_vm_alone(tmp_path):
    provider, quits = FakeProvider(running=False), []
    api = _api(tmp_path, provider, quits=quits)
    api.quit(False); api._quit_thread.join(timeout=5)
    assert provider.stops == 0 and quits == [True]


def test_quit_exits_even_when_the_vm_will_not_stop(tmp_path):
    provider, quits = FakeProvider(stop_error=RuntimeError("wsl hung")), []
    api = _api(tmp_path, provider, quits=quits)
    api.quit(False); api._quit_thread.join(timeout=5)
    assert quits == [True]


def test_quit_during_a_job_asks_first(tmp_path):
    release = threading.Event()
    provider, quits = FakeProvider(), []
    api = _api(tmp_path, provider, quits=quits,
               steps=[Step("create_vm", lambda: release.wait(5))])
    api.start_install()
    try:
        assert api.quit(False) == {"confirm": True}
        assert provider.stops == 0 and quits == []
    finally:
        release.set()
        api.jobs.join(timeout=5)


def test_quit_anyway_runs_while_a_job_is_still_running(tmp_path):
    release = threading.Event()
    provider, quits = FakeProvider(), []
    api = _api(tmp_path, provider, quits=quits,
               steps=[Step("create_vm", lambda: release.wait(5))])
    api.start_install()
    try:
        assert api.quit(True) == {"quitting": True}
        api._quit_thread.join(timeout=5)
        assert quits == [True]
    finally:
        release.set()
        api.jobs.join(timeout=5)


def test_an_install_still_ends_done_when_the_once_flag_cannot_be_saved(tmp_path, caplog):
    pushed = []
    settings = Settings(tmp_path / "settings.json")

    def broken_set(key, value):
        raise OSError("disk full")

    settings.set = broken_set
    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "state.json"),
                     push=pushed.append, probe_fn=lambda p: Readiness(),
                     steps_factory=lambda: [Step("preflight", lambda: None)],
                     settings=settings, autostart_exe=EXE, quit_app=lambda: None)
    api.start_install(); api.jobs.join(timeout=5)
    assert pushed[-1]["type"] == "done"
    assert "disk full" in caplog.text


def test_quit_exits_when_stopping_the_vm_hangs(tmp_path, caplog):
    release = threading.Event()

    class Hanging(FakeProvider):
        def stop(self):
            release.wait(10)

    quits = []
    api = _api(tmp_path, Hanging(), quits=quits, stop_timeout=0.1)
    try:
        api.quit(False); api._quit_thread.join(timeout=5)
        assert quits == [True]
        assert "timed out" in caplog.text
    finally:
        release.set()


class Machine(FakeProvider):
    def __init__(self, exists):
        super().__init__()
        self._exists = exists

    def exists(self):
        if isinstance(self._exists, Exception):
            raise self._exists
        return self._exists


def test_settings_offer_uninstall_only_when_a_vm_exists(tmp_path):
    assert _api(tmp_path, Machine(True)).get_settings()["vm_exists"] is True
    assert _api(tmp_path, Machine(False)).get_settings()["vm_exists"] is False
    # A provider that cannot tell has nothing an uninstall could safely act on.
    assert _api(tmp_path, Machine(RuntimeError("wsl.exe hung"))).get_settings()["vm_exists"] is False


class FakeVm:
    """The VM's /local-address route."""

    def __init__(self, error=None):
        self.mode, self._error = "auto", error

    def local_address(self):
        if self._error:
            raise self._error
        return {"mode": self.mode, "in_use": "dns"}

    def set_local_address(self, mode):
        if self._error:
            raise self._error
        self.mode = mode
        return self.local_address()


def test_the_address_setting_is_read_from_and_written_to_the_vm(tmp_path):
    vm = FakeVm()
    api = _api(tmp_path, client_factory=lambda p: vm)
    assert api.local_address() == {"available": True, "always": False, "error": ""}
    assert api.set_local_address(True) == {"available": True, "always": True, "error": ""}
    assert vm.mode == "always"
    api.set_local_address(False)
    assert vm.mode == "auto"


def test_the_address_setting_never_starts_a_stopped_vm(tmp_path):
    # Reading the token runs a command in the VM, which boots it on Windows.
    def dialled(provider):
        raise AssertionError("the VM was dialled")

    api = _api(tmp_path, FakeProvider(running=False), client_factory=dialled)
    for answer in (api.local_address(), api.set_local_address(True)):
        assert answer["available"] is False and "Start Eggie" in answer["error"]


def test_a_vm_without_the_address_setting_leaves_it_disabled(tmp_path):
    api = _api(tmp_path, client_factory=lambda p: FakeVm(ApiError("api_too_old", "Update it", 404)))
    assert api.local_address() == {"available": False, "always": False, "error": "Update it"}
