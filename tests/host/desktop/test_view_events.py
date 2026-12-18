"""Turning run_install's reports and exceptions into screen events.

run_install already reported a `failed` Progress for the row before it
raises, so the terminal event does not need to carry a step name -- but it
does need to distinguish the three endings, because the board offers a
different pair of buttons for each.
"""
from __future__ import annotations

from host.core.install import DeadEnd, InstallError, Progress, RebootRequired
from host.core.provider import CheckResult
from host.desktop.view import progress_event, terminal_event


def test_a_running_report_names_its_row():
    event = progress_event(Progress("bootstrap", "running"))
    assert event["type"] == "step"
    assert (event["step"], event["status"]) == ("bootstrap", "running")


def test_a_fraction_survives_for_the_download_bar():
    event = progress_event(Progress("fetch_image", "running", fraction=0.58))
    assert event["fraction"] == 0.58


def test_a_step_without_a_fraction_reports_none_not_zero():
    # Zero would draw an empty bar on every ordinary step.
    assert progress_event(Progress("connect", "running"))["fraction"] is None


def test_a_clean_run_is_done():
    assert terminal_event(None) == {"type": "done"}


def test_reboot_required_keeps_its_own_ending():
    # Rendering this as a failure would lose the resume path entirely: the
    # user would be offered a retry instead of a restart.
    assert terminal_event(RebootRequired())["type"] == "reboot"


def test_an_install_error_carries_the_step_s_own_next_move():
    exc = InstallError("fetch_image", "connection reset",
                       "Run setup again and the download continues.")
    event = terminal_event(exc)
    assert event["type"] == "failed"
    assert event["message"] == "connection reset"
    assert event["action"] == "Run setup again and the download continues."


VIRT_OFF = CheckResult("CPU virtualization available", False,
                       "Restart into BIOS/UEFI setup and enable Intel VT-x",
                       code="cpu_virtualization_off")
LOW_DISK = CheckResult("At least 10 GB free disk space", False, "only 1.0 GB free",
                       code="low_disk_space")


def test_a_dead_end_reaches_the_screen_by_code_not_by_its_text():
    event = terminal_event(DeadEnd("CPU virtualization available: Restart into BIOS",
                                   [VIRT_OFF, LOW_DISK]))
    assert (event["type"], event["code"]) == ("dead_end", "cpu_virtualization_off")
    assert event["title"] == "Your computer has virtualization turned off"
    assert event["help"] is True
    assert event["others"] == ["Not enough free disk space"]
    assert "BIOS" in event["message"], "the technical text stays in the log"
    assert "BIOS" not in event["title"] + event["text"]


def test_a_dead_end_without_a_code_still_has_words_and_no_help():
    event = terminal_event(DeadEnd("Thing: do x", [CheckResult("Thing", False, "do x")]))
    assert (event["code"], event["help"], event["text"]) == ("", False, "do x")
    assert event["others"] == []


def test_an_unexpected_exception_still_reaches_the_screen():
    event = terminal_event(ValueError("rootfs is required"))
    assert event["type"] == "failed"
    assert "rootfs is required" in event["message"]
