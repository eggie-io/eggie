"""The install job as the bridge runs it."""
from __future__ import annotations

import threading

from host.core.install import DeadEnd, InstallError, InstallState, RebootRequired, Step
from host.core.provider import CheckResult, ProviderError
from host.core.status import Readiness
from host.desktop.api import DesktopApi


class FakeProvider:
    def __init__(self, telemetry=None):
        self._telemetry = telemetry or {}

    def take_setup_telemetry(self):
        taken, self._telemetry = self._telemetry, {}
        return taken


def _api(tmp_path, steps, pushed):
    return DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"),
                      push=pushed.append,
                      probe_fn=lambda provider: Readiness(),
                      steps_factory=lambda: steps)


def _drain(api):
    api.jobs.join(timeout=5)


def test_start_install_hands_back_the_rows_to_draw(tmp_path):
    steps = [Step("preflight", lambda: None), Step("finish", lambda: None)]
    started = _api(tmp_path, steps, []).start_install()
    assert [r["name"] for r in started["rows"]] == ["preflight", "finish"]
    assert "job" in started


def test_a_successful_install_ends_in_done(tmp_path):
    pushed = []
    api = _api(tmp_path, [Step("preflight", lambda: None)], pushed)
    api.start_install()
    _drain(api)
    assert pushed[-1]["type"] == "done"
    assert [e["type"] for e in pushed if e["type"] == "step"]


def test_a_failing_step_ends_in_failed_carrying_its_action(tmp_path):
    def boom():
        raise RuntimeError("connection reset")

    pushed = []
    api = _api(tmp_path, [Step("fetch_image", boom, action="Try again later.")], pushed)
    api.start_install()
    _drain(api)

    assert pushed[-1]["type"] == "failed"
    assert pushed[-1]["action"] == "Try again later."


def test_while_the_cli_sets_up_the_window_starts_nothing_and_offers_nothing(tmp_path):
    from host.core.install import setup_lock

    ran = []
    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"), push=lambda e: None,
                     probe_fn=lambda provider: Readiness(vm_exists=True, vm_reachable=True),
                     steps_factory=lambda: [Step("preflight", lambda: ran.append(1))],
                     install_dir_factory=lambda: tmp_path / "vm")
    with setup_lock(tmp_path):
        assert api.start_install() == {"busy": True}
        home = api.home()
        asks = api.quit(False)
    # Half-way, the VM reads as broken: its Try again would stop it under the setup.
    assert [(c["state"], c["repair"]) for c in home["home"]["cards"]] == [("setting_up", "")]
    assert home["screen"] == "home" and home["action"] == ""
    assert asks == {"confirm": True}
    assert ran == []
    assert api.home()["home"]["cards"][0]["state"] == "failed"


def test_the_steps_factory_is_called_per_run_not_once(tmp_path):
    # The steps close over provider state -- provider.rootfs is assigned while
    # the list is built -- so a second run against the first run's list would
    # install against stale bindings.
    calls = []

    def factory():
        calls.append(1)
        return [Step("preflight", lambda: None)]

    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"),
                     push=lambda e: None, probe_fn=lambda p: Readiness(),
                     steps_factory=factory)
    api.start_install()
    _drain(api)
    api.start_install()
    _drain(api)
    assert len(calls) == 2


def test_resume_is_registered_before_the_machine_goes_down(tmp_path):
    """A reboot fired before RunOnce is written never comes back to setup."""
    order = []

    class RebootingProvider:
        def register_resume(self, exe_path):
            order.append("register")

        def reboot(self):
            order.append("reboot")

    api = DesktopApi(RebootingProvider(), InstallState(tmp_path / "s.json"),
                     push=lambda e: None, probe_fn=lambda p: Readiness(),
                     steps_factory=lambda: [])
    api.reboot_now()

    assert order == ["register", "reboot"]


def _reporting(tmp_path, steps, events, clock=None, provider=None):
    kwargs = {"clock": clock} if clock else {}
    api = DesktopApi(provider or FakeProvider(), InstallState(tmp_path / "s.json"),
                     push=lambda e: None, probe_fn=lambda p: Readiness(),
                     steps_factory=lambda: steps, events=events.sender, **kwargs)
    api.start_install()
    _drain(api)
    return events.sent()


def _raises(exc):
    def run():
        raise exc
    return run


def test_failed_step_reports_its_name_and_code(tmp_path, events):
    steps = [Step("preflight", lambda: None),
             Step("create_vm", _raises(ProviderError("vm_import_failed", "import failed")))]
    sent = _reporting(tmp_path, steps, events)
    assert [name for name, _ in sent] == ["env_setup_started", "env_setup_step_failed"]
    assert sent[1][1] == {"step": "create_vm", "error_code": "vm_import_failed",
                          "reason": "import failed"}


def test_a_dead_end_reports_as_preflight_with_its_checks_code(tmp_path, events):
    steps = [Step("preflight", _raises(DeadEnd("Turn on virtualization", [CheckResult(
        "CPU virtualization available", False, code="cpu_virtualization_off")])))]
    sent = _reporting(tmp_path, steps, events)
    assert sent[-1] == ("env_setup_step_failed",
                        {"step": "preflight", "error_code": "cpu_virtualization_off",
                         "reason": "Turn on virtualization"})


def test_a_failed_step_reason_leaves_without_user_name_home_path_or_email(tmp_path, events,
                                                                        monkeypatch):
    import host.desktop.api.install as api_mod

    monkeypatch.setattr(api_mod, "who", lambda: {"home": r"C:\Users\ana", "user": "ana",
                                                 "host": "ANA-PC"})
    steps = [Step("create_vm", _raises(ProviderError(
        "vm_import_failed", r"wsl --import failed for C:\Users\ana\vm by ana (ana@x.io) "
                            r"on ana-pc, log in D:\eggie\log.txt")))]
    reason = _reporting(tmp_path, steps, events)[-1][1]["reason"]
    assert reason == ("wsl --import failed for ~\\vm by <user> (<email>) on <computer>, "
                      "log in <path>")


def test_reboot_reports_neither_failure_nor_success(tmp_path, events):
    steps = [Step("preflight", lambda: None), Step("reboot_gate", _raises(RebootRequired()))]
    assert _reporting(tmp_path, steps, events) == [("env_setup_started", {})]


def test_success_reports_whole_seconds(tmp_path, events):
    times = iter([100.0, 142.7])
    sent = _reporting(tmp_path, [Step("preflight", lambda: None)], events,
                      clock=lambda: next(times))
    assert sent == [("env_setup_started", {}), ("env_setup_succeeded", {"duration_sec": 42})]


def test_a_blocked_project_name_is_counted_once_after_a_good_setup(tmp_path, events, monkeypatch):
    def refused(name):
        raise OSError(11001, "getaddrinfo failed")

    monkeypatch.setattr("host.core.local_name.socket.gethostbyname", refused)
    sent = _reporting(tmp_path, [Step("preflight", lambda: None)], events)
    assert [name for name, _ in sent] == ["env_setup_started", "env_setup_succeeded", "app_error"]
    assert sent[-1][1]["error_code"] == "local_name_unresolved"
    assert "getaddrinfo failed" in sent[-1][1]["message"]


def test_the_ending_event_carries_what_the_provider_learned(tmp_path, events):
    times = iter([100.0, 142.7])
    sent = _reporting(tmp_path, [Step("preflight", lambda: None)], events,
                      clock=lambda: next(times),
                      provider=FakeProvider({"wsl_update_attempts": 2}))
    assert sent[-1] == ("env_setup_succeeded",
                        {"duration_sec": 42, "wsl_update_attempts": 2})


def test_a_failed_step_event_carries_what_the_provider_learned(tmp_path, events):
    steps = [Step("remediate", lambda: None),
             Step("create_vm", _raises(ProviderError("vm_import_failed", "import failed")))]
    sent = _reporting(tmp_path, steps, events,
                      provider=FakeProvider({"wsl_update_attempts": 1}))
    assert sent[-1] == ("env_setup_step_failed", {"step": "create_vm",
                        "error_code": "vm_import_failed", "reason": "import failed",
                        "wsl_update_attempts": 1})


def test_show_me_how_opens_only_the_pages_the_app_knows(tmp_path):
    opened = []
    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"),
                     push=lambda e: None, probe_fn=lambda p: Readiness(),
                     open_url=opened.append)
    assert api.open_help("cpu_virtualization_off") == {"ok": True}
    assert api.open_help("low_disk_space") == {"ok": False}
    assert api.open_help("https://evil.example") == {"ok": False}
    assert opened == ["https://eggie.io/docs/enable-virtualization"]
