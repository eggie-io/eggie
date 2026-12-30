from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from host.core.constants import SERVICE_API_URL
from host.core.events import (
    ERROR_CODES,
    EventSender,
    error_code,
    error_place,
    events_base,
    failure_reason,
    sanitize,
)
from host.core.install import InstallError
from host.core.provider import VmUnresponsive

CONTEXT = {"app_version": "0.9.1", "os": "windows", "os_version": "10.0.26100", "arch": "AMD64"}


def test_sanitize_strips_a_windows_user_folder_with_a_space():
    text = r"cannot open C:\Users\Ana Maria\AppData\Local\Eggie\vm.vhdx for ana@x.io"
    out = sanitize(text, home=r"C:\Users\Ana Maria", user="Ana Maria")
    assert "Ana" not in out and "Maria" not in out and "ana@x.io" not in out
    assert out.startswith("cannot open ~")


def test_sanitize_hides_a_home_folder_in_escaped_and_wsl_forms_when_user_differs():
    home, user = r"C:\Users\Ana Maria", "amaria"
    err = subprocess.CalledProcessError(1, [r"C:\Users\Ana Maria\AppData\Local\Eggie\vm"])
    for text in (str(err), "failed /mnt/c/Users/Ana Maria/x"):
        out = sanitize(text, home=home, user=user)
        assert "Ana" not in out and "Maria" not in out, out


def test_sanitize_hides_other_absolute_paths_and_caps_length():
    out = sanitize("bad /opt/x/y.sh and " + "z" * 400, home="/home/u", user="u")
    assert "<path>" in out and len(out) <= 200


def test_a_network_share_is_cleaned_like_any_path():
    out = sanitize(r"could not read \\fs01.corp\images\sxs now", home="", user="")
    assert out == "could not read <path> now"


def test_a_file_error_under_the_home_folder_keeps_the_file_name():
    # Python doubles the backslashes in a file error; that is not a network share.
    error = FileNotFoundError(2, "No such file", "C:\\Users\\Ana\\Eggie\\cache\\ubuntu.wsl")
    assert "ubuntu.wsl" in sanitize(str(error), home="C:\\Users\\Ana", user="Ana")


def test_sanitize_keeps_the_end_of_a_long_error_where_the_cause_is():
    out = sanitize("installing Eggie failed: " + "noise " * 100 + "could not reach ghcr.io (no answer)",
                   home="", user="")
    assert out.startswith("installing Eggie failed: ") and out.endswith("could not reach ghcr.io (no answer)")
    assert len(out) == 200


def test_sanitize_cleans_before_it_cuts():
    # A name cut in half would no longer match and would leave the computer.
    for pad in range(120, 180):
        out = sanitize("x " * 60 + "Ana Maria" + " y" * (pad // 2), home="", user="Ana Maria")
        assert "Ana" not in out and "Maria" not in out


def test_sanitize_hides_the_computer_name_on_its_own_and_without_its_domain():
    # On WSL the guest's host name is the Windows computer name, often the person's.
    out = sanitize("sudo: unable to resolve host ANAS-MACBOOK-PRO; ssh anas-macbook-pro.local",
                   home="", user="", host="Anas-MacBook-Pro.local")
    assert out == "sudo: unable to resolve host <computer>; ssh <computer>"


def test_sanitize_leaves_only_text_json_can_carry():
    # The service refuses a body with a lone surrogate, losing the whole event.
    out = sanitize("cannot open caf\udcff", home="", user="")
    assert out == "cannot open caf?"


def test_sanitize_keeps_urls_intact():
    out = sanitize("cannot reach https://app.eggie.io/x", home="/home/u", user="u")
    assert "https://app.eggie.io/x" in out


def test_error_code_uses_the_install_errors_cause_and_hresult():
    cause = VmUnresponsive("Wsl/Service/CreateInstance/0x8007274C")
    try:
        try:
            raise cause
        except VmUnresponsive as e:
            raise InstallError("create_vm", "failed") from e
    except InstallError as wrapped:
        assert error_code(wrapped) == "vm_unresponsive:0x8007274c"


def test_error_code_falls_back_to_the_class_name():
    assert error_code(KeyError("x")) == "KeyError"


def _raise_in(module: str):
    # A frozen app's file names hold the person's temp folder; only the module name may leave.
    source = "import json\ndef install():\n    json.loads('{')\n"
    namespace = {"__name__": module}
    exec(compile(source, r"C:\Users\ana\AppData\Local\Temp\_MEI1\x.py", "exec"), namespace)
    try:
        namespace["install"]()
    except ValueError as exc:
        return exc
    raise AssertionError("did not raise")


def test_error_place_names_our_deepest_frame_not_a_path():
    assert error_place(_raise_in("host.desktop.api")) == "host.desktop.api.install:3"


def test_error_place_falls_back_to_the_deepest_frame_outside_our_code():
    where = error_place(_raise_in("webview.util"))
    assert where.startswith("json.decoder.")
    assert re.fullmatch(r"[A-Za-z0-9_.<>:]{1,120}", where)


def test_error_place_is_empty_for_an_error_never_raised():
    assert error_place(OSError("x")) == ""


def test_failure_reason_is_the_step_message_cleaned_of_who_and_where():
    exc = InstallError("create_vm", r"wsl --import failed for C:\Users\ana\vm: "
                                    "mail ana@x.io, see /opt/eggie/log, user ana")
    reason = failure_reason(exc, home=r"C:\Users\ana", user="ana")
    assert reason == "wsl --import failed for ~\\vm: mail <email>, see <path> user <user>"


def test_source_run_sends_nothing_without_the_env_var():
    assert events_base(frozen=False, env={}) is None
    assert events_base(frozen=False, env={"EGGIE_EVENTS_URL": "http://s/api"}) == "http://s/api"
    assert events_base(frozen=True, env={}) == SERVICE_API_URL


def test_sender_posts_the_contract_body():
    seen = []
    sender = EventSender("http://s/api", CONTEXT, post=lambda u, b: seen.append((u, json.loads(b))))
    sender.send("app_launch", {"background": False})
    sender.flush()
    assert seen == [("http://s/api/v1/desktop-events", {
        "event": "app_launch", "session_id": sender.session_id,
        "properties": {"background": False}, "context": CONTEXT})]


def test_flush_gives_up_after_its_timeout_when_the_service_hangs():
    release = threading.Event()
    sender = EventSender("http://s/api", CONTEXT, post=lambda u, b: release.wait())
    sender.send("app_launch", {"background": False})
    t0 = time.monotonic()
    sender.flush(timeout=0.2)
    elapsed = time.monotonic() - t0
    release.set()
    assert elapsed < 1.0


def test_the_worker_survives_a_failing_post():
    bodies = []

    def post(url, body):
        if not bodies and not calls:
            calls.append(1)
            raise OSError("down")
        bodies.append(body)

    calls = []
    sender = EventSender("http://s/api", CONTEXT, post=post)
    sender.send("app_launch", {"background": True})
    sender.flush()
    sender.send("app_launch", {"background": False})
    sender.flush()
    assert len(bodies) == 1 and b'"background": false' in bodies[0]


def test_error_codes_match_the_public_doc():
    doc = Path(__file__).resolve().parents[2] / "docs" / "desktop-events.md"
    table = doc.read_text(encoding="utf-8").split("| Code |", 1)[1]
    parsed = set(re.findall(r"^\| `([a-z0-9_]+)` \|", table, re.M))
    assert parsed and parsed == ERROR_CODES
