from __future__ import annotations

import re

from ..core.provider import Diagnosis, CheckResult
from .wsl_encoding import decode_wsl

MIN_BUILD = 19045
MIN_FREE_GB = 10.0
# From here on WSL works without its own Windows feature, on the platform alone.
WINDOWS_11 = 22000


def diagnose_wsl2(runner, wsl="wsl.exe") -> Diagnosis:
    checks: list[CheckResult] = []

    ver = runner([wsl, "--version"])
    has_version = (ver.returncode == 0
                   and parse_wsl_version(decode_wsl(ver.stdout)) is not None)
    checks.append(CheckResult(
        "wsl --version available", has_version,
        None if has_version else "run `wsl --update` (in-box WSL is too old)"))

    state = runner(["powershell", "-NoProfile", "-Command", VM_PLATFORM_QUERY])
    platform_ok = parse_vm_platform(state.stdout.decode("utf-8", "replace")) is not False
    checks.append(CheckResult(
        "Virtual Machine Platform is on", platform_ok,
        None if platform_ok else
        "run setup again, or tick it in \"Turn Windows features on or off\", "
        "then restart the computer"))

    # Conflicts (Hyper-V / VirtualBox / AV) silently break VM creation.
    # We cannot always detect them; surface guidance as a non-blocking note.
    checks.append(CheckResult(
        "no known hypervisor conflict", True,
        "if create fails: check VirtualBox/antivirus"))

    return Diagnosis(checks)


def parse_wsl_version(text: str) -> tuple[int, ...] | None:
    # The label is in Windows' own language; the first line is always WSL's version.
    first = text.strip().split("\n", 1)[0].strip()
    match = re.search(r"[:：]\s*(\d+(?:\.\d+){2,3})$", first)
    if not match:
        return None
    return tuple(int(p) for p in match.group(1).split("."))


# Whether the VM service is there, then the feature's InstallState. Neither is
# enough alone: Hyper-V brings the same service, and the feature can read as on
# before the restart that starts the service.
VM_PLATFORM_QUERY = (
    "[int][bool](Get-Service vmcompute -ErrorAction SilentlyContinue); "
    "(Get-CimInstance Win32_OptionalFeature "
    "-Filter 'Name=''VirtualMachinePlatform''').InstallState")
_FEATURE_DISABLED = "2"


def parse_vm_platform(text: str) -> bool | None:
    """None when Windows did not say, which must not hold up setup."""
    service, state, *_ = [*text.split(), "", ""]
    if service == "0" or state == _FEATURE_DISABLED:
        return False
    return True if service == "1" and state else None


def preflight_checks(*, wsl_version_text: str, build: int,
                     hypervisor_present: bool, firmware_virtualization: bool,
                     free_gb: float, wsl_features_enabled: bool,
                     vm_platform_on: bool | None = None) -> Diagnosis:
    checks: list[CheckResult] = []

    build_ok = build >= MIN_BUILD
    checks.append(CheckResult(
        f"Windows build {build} supports WSL2", build_ok,
        None if build_ok else
        f"Windows build {MIN_BUILD} or newer is required; run Windows Update",
        code=None if build_ok else "windows_build_too_old"))

    # A running hypervisor proves virtualization works even when the firmware
    # flag reads False, which it does once Hyper-V has claimed the CPU.
    virt_ok = hypervisor_present or firmware_virtualization
    checks.append(CheckResult(
        "CPU virtualization available", virt_ok,
        None if virt_ok else
        "Restart into BIOS/UEFI setup and enable Intel VT-x or AMD-V "
        "(often called 'Virtualization Technology' or 'SVM Mode')",
        code=None if virt_ok else "cpu_virtualization_off"))

    wsl_ok = parse_wsl_version(wsl_version_text) is not None
    # `wsl --status` also fails while WSL's service hangs or updates. On Windows
    # 10 it is the only sign of WSL's own feature being off, so there it counts.
    seen_on = bool(vm_platform_on and wsl_ok and build >= WINDOWS_11)
    features_ok = vm_platform_on is not False and (wsl_features_enabled or seen_on)
    checks.append(CheckResult(
        "Windows virtualization features enabled", features_ok,
        None if features_ok else
        "We'll turn on the Windows features WSL2 needs "
        "(Virtual Machine Platform and Windows Subsystem for Linux) "
        "for you; your PC will need to restart afterward",
        remedy=None if features_ok else "enable_wsl_features"))

    checks.append(CheckResult(
        "Store WSL installed", wsl_ok,
        None if wsl_ok else "we will install it for you",
        remedy=None if wsl_ok else "update_wsl"))

    disk_ok = free_gb >= MIN_FREE_GB
    checks.append(CheckResult(
        f"At least {MIN_FREE_GB:.0f} GB free disk space", disk_ok,
        None if disk_ok else
        f"only {free_gb:.1f} GB free; free up space and run setup again",
        code=None if disk_ok else "low_disk_space"))

    return Diagnosis(checks)
