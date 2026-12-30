import pytest

from host.providers.wsl_checks import parse_vm_platform, parse_wsl_version, preflight_checks

# Captured from a real `wsl --version` on Windows 11.
REAL_WSL_VERSION = """WSL version: 2.3.26.0
Kernel version: 5.15.167.4-1
WSLg version: 1.0.65
MSRDC version: 1.2.5620
Direct3D version: 1.611.1-81528511
DXCore version: 10.0.26100.1-240331-1435.ge-release
Windows version: 10.0.26100.2314"""

HEALTHY = dict(wsl_version_text=REAL_WSL_VERSION, build=26100,
               hypervisor_present=True, firmware_virtualization=True,
               free_gb=120.0, wsl_features_enabled=True)


def test_parses_a_real_wsl_version_banner():
    assert parse_wsl_version(REAL_WSL_VERSION) == (2, 3, 26, 0)


def test_returns_none_for_inbox_wsl_which_has_no_version_command():
    # Old in-box WSL prints usage text to stderr instead of a version.
    assert parse_wsl_version("Invalid command line option: --version") is None


def test_parses_the_version_banner_of_a_windows_in_another_language():
    # Read as missing, it would ask for administrator approval on every setup run.
    assert parse_wsl_version("WSL-Version: 2.3.26.0\nKernelversion: 5.15.167.4-1") == (2, 3, 26, 0)
    assert parse_wsl_version("WSL 版本： 2.3.26.0\n内核版本： 5.15.167.4-1") == (2, 3, 26, 0)


@pytest.mark.parametrize("text, on", [
    ("1\r\n1\r\n", True),       # a computer whose kitchen runs
    ("0\r\n2\r\n", False),      # turned off
    ("0\r\n1\r\n", False),      # turned on, Windows not restarted yet
    ("1\r\n2\r\n", False),      # Hyper-V brings the service, not the platform
    ("0\r\n", False),
    ("1\r\n", None),             # the feature query was refused
    ("", None),                   # PowerShell did not run
])
def test_the_virtual_machine_platform_is_off_only_when_windows_says_so(text, on):
    assert parse_vm_platform(text) is on


def test_a_missing_vm_platform_is_fixable_even_when_wsl_status_succeeds():
    diag = preflight_checks(**{**HEALTHY, "vm_platform_on": False})
    assert [c.remedy for c in diag.fixable] == ["enable_wsl_features"]


def test_a_failing_wsl_status_alone_does_not_ask_for_a_restart():
    # --status asks WSL's service, which can hang or be updating.
    diag = preflight_checks(**{**HEALTHY, "wsl_features_enabled": False, "vm_platform_on": True})
    assert diag.ok is True


def test_windows_10_still_gets_the_wsl_feature_it_needs():
    # There WSL's service refuses to work without its own feature, while
    # `wsl --version` answers: only the failing --status tells.
    diag = preflight_checks(**{**HEALTHY, "build": 19045, "wsl_features_enabled": False,
                               "vm_platform_on": True})
    assert [c.remedy for c in diag.fixable] == ["enable_wsl_features"]


def test_an_unreadable_vm_platform_does_not_hold_up_a_working_computer():
    assert preflight_checks(**{**HEALTHY, "vm_platform_on": None}).ok is True


def test_a_healthy_host_has_no_blocking_checks():
    assert preflight_checks(**HEALTHY).ok is True


def test_firmware_virtualization_off_is_a_dead_end():
    diag = preflight_checks(**{**HEALTHY, "hypervisor_present": False,
                               "firmware_virtualization": False})
    labels = [c.label for c in diag.dead_ends]
    assert any("virtualization" in l.lower() for l in labels)
    bios = next(c for c in diag.dead_ends if "virtualization" in c.label.lower())
    assert "BIOS" in bios.fix or "UEFI" in bios.fix


def test_hypervisor_running_counts_as_virtualization_available():
    # Once WSL2/Hyper-V is running, firmware flags can read False; the
    # hypervisor being present is proof enough.
    diag = preflight_checks(**{**HEALTHY, "firmware_virtualization": False,
                               "hypervisor_present": True})
    assert diag.ok is True


def test_missing_store_wsl_is_fixable_not_a_dead_end():
    diag = preflight_checks(**{**HEALTHY, "wsl_version_text": ""})
    assert [c.remedy for c in diag.fixable] == ["update_wsl"]
    assert diag.dead_ends == []


def test_old_windows_build_is_a_dead_end():
    diag = preflight_checks(**{**HEALTHY, "build": 18363})
    assert any("Windows" in c.label for c in diag.dead_ends)


def test_low_disk_space_is_a_dead_end():
    diag = preflight_checks(**{**HEALTHY, "free_gb": 3.2})
    assert any("disk" in c.label.lower() for c in diag.dead_ends)


def test_wsl_features_disabled_is_fixable_not_a_dead_end():
    # This is the case that proves the auto-fix/reboot path is reachable:
    # a missing Windows feature must route through apply_remedy, not a
    # BIOS-style dead end no code can act on.
    diag = preflight_checks(**{**HEALTHY, "wsl_features_enabled": False})
    assert [c.remedy for c in diag.fixable] == ["enable_wsl_features"]
    assert diag.dead_ends == []


def test_a_dead_end_reaches_run_install_with_the_first_checks_code(tmp_path):
    import pytest
    from host.core.events import error_code
    from host.core.install import DeadEnd, InstallState, Step, preflight_step, run_install
    from host.core.provider import Diagnosis

    class Provider:
        def preflight(self):
            return preflight_checks(**{**HEALTHY, "hypervisor_present": False,
                                       "firmware_virtualization": False,
                                       "free_gb": 1.0, "build": 1})

    steps = [Step("Check", lambda: preflight_step(Provider()))]
    with pytest.raises(DeadEnd) as e:
        run_install(steps, InstallState(tmp_path / "s.json"), lambda p: None)
    assert error_code(e.value) == "windows_build_too_old"


def test_each_dead_end_check_names_its_code():
    diag = preflight_checks(**{**HEALTHY, "hypervisor_present": False,
                               "firmware_virtualization": False, "free_gb": 1.0})
    assert sorted(c.code for c in diag.dead_ends) == ["cpu_virtualization_off", "low_disk_space"]


VIRT_OFF_LOW_DISK = {**HEALTHY, "hypervisor_present": False,
                     "firmware_virtualization": False, "free_gb": 1.0}


def _dead_end(**checks):
    import pytest
    from host.core.install import DeadEnd, preflight_step

    class Provider:
        def preflight(self):
            return preflight_checks(**checks)

    with pytest.raises(DeadEnd) as e:
        preflight_step(Provider())
    return e.value


def test_a_dead_end_carries_every_failing_check_in_order():
    e = _dead_end(**VIRT_OFF_LOW_DISK)
    assert [c.code for c in e.checks] == ["cpu_virtualization_off", "low_disk_space"]
    assert e.code == "cpu_virtualization_off"


def test_virtualization_off_reads_in_plain_words():
    from host.core.install import dead_end_copy

    copy = dead_end_copy(_dead_end(**VIRT_OFF_LOW_DISK).checks[0])
    assert copy.title == "Your computer has virtualization turned off"
    assert copy.help_url == "https://eggie.io/docs/enable-virtualization"
    words = copy.title + copy.text
    assert "VT-x" not in words and "BIOS" not in words
    assert "virtualization available" not in words


def test_each_preflight_dead_end_has_its_own_plain_title():
    from host.core.install import dead_end_copy

    e = _dead_end(**{**VIRT_OFF_LOW_DISK, "build": 1})
    assert [dead_end_copy(c).title for c in e.checks] == [
        "Windows needs an update first",
        "Your computer has virtualization turned off",
        "Not enough free disk space"]


def test_an_uncatalogued_dead_end_falls_back_to_its_fix():
    from host.core.install import dead_end_copy
    from host.core.provider import CheckResult

    copy = dead_end_copy(CheckResult("Thing", False, "do x"))
    assert copy.title == "This computer needs a change before setup can continue"
    assert (copy.text, copy.help_url) == ("do x", "")


def test_help_url_comes_only_from_the_table():
    from host.core.install import help_url

    assert help_url("cpu_virtualization_off") == "https://eggie.io/docs/enable-virtualization"
    assert help_url("low_disk_space") == ""
    assert help_url("https://evil.example") == ""
    assert help_url(None) == ""
