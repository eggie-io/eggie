import threading
import time

import pytest

from host.core.events import error_code
from host.providers.wsl2 import ELEVATION_DECLINED, RUNONCE_KEY, Wsl2Provider

HEALTHY_FACTS = dict(
    wsl_version_text="WSL version: 2.3.26.0", build=26100,
    hypervisor_present=True, firmware_virtualization=True, free_gb=120.0,
    wsl_features_enabled=True)


def make(**kwargs):
    defaults = dict(runner=lambda argv: type("R", (), {
        "returncode": 0, "stdout": b"", "stderr": b""})(),
        facts=lambda: dict(HEALTHY_FACTS))
    return Wsl2Provider(**{**defaults, **kwargs})


def test_preflight_uses_gathered_facts():
    assert make().preflight().ok is True
    degraded = make(facts=lambda: {**HEALTHY_FACTS, "free_gb": 1.0})
    assert degraded.preflight().ok is False


def test_enable_features_remedy_runs_elevated_not_in_process():
    calls = []
    provider = make(elevator=lambda exe, args: calls.append((exe, args)) or 0)
    provider.apply_remedy("enable_wsl_features")
    assert calls == [("wsl.exe", ["--install", "--no-distribution"])]


def test_a_declined_uac_prompt_raises():
    provider = make(elevator=lambda exe, args: ELEVATION_DECLINED)
    with pytest.raises(RuntimeError, match="administrator"):
        provider.apply_remedy("enable_wsl_features")


def test_an_elevated_command_that_ran_but_failed_is_not_a_success():
    # The elevator returns the child's real exit code, so `wsl --install`
    # rejected by policy must not leave the run believing features are on.
    provider = make(elevator=lambda exe, args: 4294967295)
    with pytest.raises(RuntimeError, match="could not be completed"):
        provider.apply_remedy("enable_wsl_features")
    assert provider.reboot_required() is False, \
        "a failed feature enablement must not ask the user to reboot"


def test_unknown_remedy_is_a_programming_error():
    with pytest.raises(ValueError, match="unknown remedy"):
        make().apply_remedy("make_coffee")


def test_reboot_is_required_only_after_features_were_enabled():
    provider = make(elevator=lambda exe, args: 0)
    assert provider.reboot_required() is False
    provider.apply_remedy("enable_wsl_features")
    assert provider.reboot_required() is True


def test_register_resume_writes_a_self_deleting_runonce_value():
    written = []
    provider = make(registry_writer=lambda key, name, value:
                    written.append((key, name, value)))
    provider.register_resume(r"C:\Apps\Eggie\eggie.exe")
    assert written == [(RUNONCE_KEY, "EggieSetup",
                        r'"C:\Apps\Eggie\eggie.exe" setup --resume')]


def test_a_restart_asked_for_from_the_console_build_reopens_the_window(tmp_path):
    (tmp_path / "eggie-app.exe").write_bytes(b"")
    written = []
    provider = make(registry_writer=lambda key, name, value: written.append(value))
    provider.register_resume(str(tmp_path / "eggie.exe"))
    assert written == [f'"{tmp_path / "eggie-app.exe"}" setup --resume']


def test_image_selection_follows_architecture():
    assert "amd64" in make(arch="amd64").image().url
    assert "arm64" in make(arch="arm64").image().url


def test_default_install_dir_is_importable_without_circular_import():
    # _default_facts measures disk space under default_install_dir(), not
    # sys.prefix; this only guards against the circular import that local
    # importing avoids, since disk measurement itself can't run on Linux.
    from host.providers import default_install_dir
    from host.providers.wsl2 import _default_facts
    assert callable(default_install_dir) and callable(_default_facts)


def test_elevation_and_remedy_failures_carry_catalogued_codes(tmp_path):
    declined = make(elevator=lambda exe, args: ELEVATION_DECLINED)
    with pytest.raises(RuntimeError) as e:
        declined.apply_remedy("enable_wsl_features")
    assert e.value.code == "elevation_declined"
    for remedy, code in (("enable_wsl_features", "wsl_features_failed"),
                         ("update_wsl", "wsl_update_failed")):
        with pytest.raises(RuntimeError) as e:
            make(install_dir=tmp_path / "vm",
                 elevator=lambda exe, args: 1).apply_remedy(remedy, lambda m: None)
        assert e.value.code == code


def _updating(tmp_path, codes, returns, *, folder="vm", between=None):
    """A provider whose elevated PowerShell records `codes` as its tries."""
    install_dir = tmp_path / folder / "vm"
    status = install_dir.parent / "wsl-update.txt"
    calls = []

    def elevator(exe, args):
        calls.append((exe, args))
        for i, code in enumerate(codes):
            with status.open("a") as f:
                f.write(f"{code}\n")
            if between and i == 0:
                between()
        return returns

    return make(install_dir=install_dir, elevator=elevator), calls


def _script(args):
    import base64
    return base64.b64decode(args[args.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_an_update_that_works_on_the_second_try_passes(tmp_path):
    provider, calls = _updating(tmp_path, [1, 0], 0)
    provider.apply_remedy("update_wsl", lambda message: None)
    assert len(calls) == 1, "every try must run behind the one permission prompt"
    assert provider.take_setup_telemetry() == {"wsl_update_attempts": 2}
    assert provider.take_setup_telemetry() == {}, \
        "a later run in the same session must not report this update again"


def test_an_update_that_fails_three_times_is_wsl_update_failed(tmp_path):
    provider, _ = _updating(tmp_path, [1, 1, 1], 1)
    with pytest.raises(RuntimeError) as e:
        provider.apply_remedy("update_wsl", lambda message: None)
    assert e.value.code == "wsl_update_failed"
    assert "1, 1, 1" in str(e.value)
    assert provider.take_setup_telemetry() == {"wsl_update_attempts": 3}


def test_a_declined_prompt_is_elevation_declined_and_counts_no_tries(tmp_path):
    provider, _ = _updating(tmp_path, [], ELEVATION_DECLINED)
    with pytest.raises(RuntimeError) as e:
        provider.apply_remedy("update_wsl", lambda message: None)
    assert e.value.code == "elevation_declined"
    assert provider.take_setup_telemetry() == {}


def test_a_powershell_that_wrote_nothing_fails_with_its_code(tmp_path):
    provider, _ = _updating(tmp_path, [], 5)
    with pytest.raises(RuntimeError) as e:
        provider.apply_remedy("update_wsl", lambda message: None)
    assert e.value.code == "wsl_update_failed"
    assert "code 5" in str(e.value)
    assert provider.take_setup_telemetry() == {}


def test_the_row_says_it_is_trying_again_while_it_waits(tmp_path):
    import threading

    from host.providers.wsl2 import RETRYING
    said = []
    heard = threading.Event()

    def say(message):
        said.append(message)
        if message == RETRYING:
            heard.set()

    provider, _ = _updating(tmp_path, [1, 0], 0, between=lambda: heard.wait(5))
    provider.apply_remedy("update_wsl", say)
    assert said[1:] == [RETRYING]


def test_a_status_file_left_by_an_earlier_run_is_not_counted(tmp_path):
    provider, _ = _updating(tmp_path, [0], 0)
    (tmp_path / "vm" / "wsl-update.txt").parent.mkdir(parents=True)
    (tmp_path / "vm" / "wsl-update.txt").write_text("1\n1\n")
    provider.apply_remedy("update_wsl", lambda message: None)
    assert provider.take_setup_telemetry() == {"wsl_update_attempts": 1}


QUOTES = "'\u2018\u2019\u201a\u201b"


@pytest.mark.parametrize("quote", list(QUOTES))
def test_no_quote_in_the_user_folder_can_end_the_scripts_path_literal(tmp_path, quote):
    # PowerShell ends a '...' literal at any of these, and reads two as one.
    import re
    provider, calls = _updating(tmp_path, [0], 0, folder=f"O{quote}Brien")
    provider.apply_remedy("update_wsl", lambda message: None)
    script = _script(calls[0][1])
    literal = script.splitlines()[0].removeprefix("$s = '").removesuffix("'")
    assert not re.search(f"(?<![{QUOTES}])[{QUOTES}](?![{QUOTES}])", literal.replace(quote * 2, "")), \
        "an undoubled quote would end the literal"
    assert literal.replace(quote * 2, quote) == str(tmp_path / f"O{quote}Brien" / "wsl-update.txt")


def test_the_elevated_command_line_fits_shellexecute_for_a_long_profile_path(tmp_path):
    # ShellExecuteEx caps the command line at INTERNET_MAX_URL_LENGTH (2048).
    long_folder = "john.smith.CONTOSO-" + "x" * (120 - len(str(tmp_path)) - 40)
    provider, calls = _updating(tmp_path, [0], 0, folder=long_folder)
    provider.apply_remedy("update_wsl", lambda message: None)
    assert len(str(tmp_path / long_folder / "wsl-update.txt")) >= 100
    assert len(" ".join(calls[0][1])) < 2048


def test_the_last_try_downloads_from_the_web(tmp_path):
    provider, calls = _updating(tmp_path, [0], 0)
    provider.apply_remedy("update_wsl", lambda message: None)
    exe, args = calls[0]
    assert exe == "powershell.exe"
    script = _script(args)
    assert script.count("--web-download") == 1
    assert script.rindex("--update") < script.index("--web-download")


def test_an_elevator_that_breaks_surfaces_its_own_error(tmp_path):
    def broken(exe, args):
        raise OSError("ShellExecuteExW is unavailable")

    provider = make(install_dir=tmp_path / "vm", elevator=broken)
    with pytest.raises(OSError, match="ShellExecuteExW"):
        provider.apply_remedy("update_wsl", lambda message: None)


FEATURES_OFF = {**HEALTHY_FACTS, "vm_platform_on": False}


def _features(tmp_path, *, booted_at, facts=FEATURES_OFF, elevator=None, **kwargs):
    """A provider in a fresh process, as after a restart, on the same disk."""
    calls = []
    provider = make(install_dir=tmp_path / "vm", facts=lambda: dict(facts),
                    boot_time=lambda: booted_at,
                    elevator=elevator or (lambda exe, args: calls.append(args) or 0), **kwargs)
    return provider, calls


def _remedy(provider, say=lambda message: None):
    for check in provider.preflight().fixable:
        provider.apply_remedy(check.remedy, say)


def test_features_still_off_after_the_restart_stop_instead_of_restarting_again(tmp_path):
    before, _ = _features(tmp_path, booted_at=time.time() - 3600)
    _remedy(before)
    assert before.reboot_required()

    after, calls = _features(tmp_path, booted_at=time.time() + 60)
    with pytest.raises(RuntimeError) as e:
        _remedy(after)
    assert e.value.code == "wsl_features_still_off"
    assert calls == [] and not after.reboot_required()

    # Trying again must be able to work: the person may have changed something.
    again, calls = _features(tmp_path, booted_at=time.time() - 60)
    _remedy(again)
    assert len(calls) == 1 and again.reboot_required()


def test_setup_reopened_before_the_restart_asks_for_it_without_a_second_prompt(tmp_path):
    booted = time.time() - 3600
    _remedy(_features(tmp_path, booted_at=booted)[0])
    reopened, calls = _features(tmp_path, booted_at=booted)
    _remedy(reopened)
    assert calls == [] and reopened.reboot_required()


def test_features_that_came_on_are_forgotten_so_turning_them_off_later_is_fixed(tmp_path):
    _remedy(_features(tmp_path, booted_at=time.time() - 3600)[0])
    _remedy(_features(tmp_path, booted_at=time.time() + 60,
                      facts={**HEALTHY_FACTS, "vm_platform_on": True})[0])
    later, calls = _features(tmp_path, booted_at=time.time() + 120)
    _remedy(later)
    assert len(calls) == 1 and later.reboot_required()


def test_wsl_status_failing_after_the_restart_does_not_stop_setup(tmp_path):
    # Only the platform itself proves the features are off; an older wsl.exe
    # also fails --status for reasons the VM does not care about.
    facts = {**HEALTHY_FACTS, "wsl_version_text": "", "wsl_features_enabled": False,
             "vm_platform_on": True}
    _features(tmp_path, booted_at=time.time() - 3600,
              facts=facts)[0].apply_remedy("enable_wsl_features")
    after, calls = _features(tmp_path, booted_at=time.time() + 60, facts=facts)
    after.preflight()
    after.apply_remedy("enable_wsl_features")
    assert calls == [] and not after.reboot_required()


@pytest.mark.parametrize("boots, prompts", [(True, 0), (False, 1)])
def test_a_vm_that_runs_without_the_platform_is_left_alone(tmp_path, boots, prompts):
    # Hyper-V alone can run it; a prompt and a restart would fix nothing.
    def runner(argv):
        listing = "-l" in argv
        return type("R", (), {"returncode": 0 if listing or boots else 1, "stderr": b"",
                              "stdout": "eggie-vm".encode("utf-16-le") if listing else b""})()
    provider, calls = _features(tmp_path, booted_at=0, runner=runner)
    _remedy(provider)
    assert len(calls) == prompts and provider.reboot_required() is bool(prompts)


def test_a_hung_vm_does_not_keep_the_features_off(tmp_path):
    def runner(argv):
        listing = "-l" in argv
        return type("R", (), {
            "returncode": 0 if listing else 1, "stdout": b"eggie-vm" if listing else b"",
            "stderr": b"" if listing else b"Wsl/Service/CreateInstance/0x8007274c"})()
    provider, calls = _features(tmp_path, booted_at=0, runner=runner)
    _remedy(provider)
    assert len(calls) == 1 and provider.reboot_required()


def _dism_log(root, *lines):
    log = root / "Logs" / "DISM" / "dism.log"
    log.parent.mkdir(parents=True)
    log.write_text("\n".join(lines) + "\n")


def test_a_failed_feature_says_what_windows_logged(tmp_path):
    def fails(exe, args):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        _dism_log(
            tmp_path / "Windows",
            "2026-01-01 10:00:00, Error                 DISM   DISM Package Manager: PID=1 "
            "TID=2 An old failure. - COld(hr:0x80070003)",
            f"{now}, Error                 DISM   DISM Package Manager: PID=9 TID=8 Failed "
            r"to open \\fs01.corp\images\sxs for C:\Users\Other Admin. "
            "- CDISMPackageManager::Internal_Finalize(hr:0x800f0922)",
            f"{now}, Info                  DISM   DISM.EXE: PID=9 TID=8 Exiting")
        return 4294967295

    provider, _ = _features(tmp_path, booted_at=0, elevator=fails,
                            env={"SystemRoot": str(tmp_path / "Windows")})
    with pytest.raises(RuntimeError) as e:
        _remedy(provider)
    assert "CDISMPackageManager::Internal_Finalize" in str(e.value)
    # DISM names network shares and other people's folders, and this text is sent.
    assert "fs01" not in str(e.value) and "Other Admin" not in str(e.value)
    assert error_code(e.value) == "wsl_features_failed:0x800f0922"


def test_an_old_windows_error_is_not_blamed_for_a_new_failure(tmp_path):
    _dism_log(tmp_path / "Windows",
              "2026-01-01 10:00:00, Error  DISM   DISM Package Manager: PID=1 TID=2 "
              "An old failure. - COld(hr:0x80070003)")
    provider, _ = _features(tmp_path, booted_at=0, elevator=lambda exe, args: 1,
                            env={"SystemRoot": str(tmp_path / "Windows")})
    with pytest.raises(RuntimeError) as e:
        _remedy(provider)
    assert error_code(e.value) == "wsl_features_failed"


def test_a_long_wait_for_windows_says_it_is_still_going(tmp_path):
    told = threading.Event()
    said = []

    def say(message):
        said.append(message)
        if len(said) == 2:
            told.set()

    ticks = iter(range(0, 10**6, 200))
    provider, _ = _features(tmp_path, booted_at=0, clock=lambda: next(ticks),
                            elevator=lambda exe, args: 0 if told.wait(10) else 1)
    _remedy(provider, say)
    assert len(said) == 2 and "still" in said[1].lower()
