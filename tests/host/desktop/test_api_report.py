"""The Send report bridge: what is previewed is what is sent, and who it names."""
from __future__ import annotations

import json
import time

from host.core.events import EventSender
from host.core.install import InstallState, Step
from host.core.status import Readiness
from host.desktop.api import DesktopApi
from host.desktop.view import REPORT_SCREENS


class FakeProvider:
    def take_setup_telemetry(self):
        return {}


class FakeAccount:
    def __init__(self, signed_in, email="me@b.co"):
        self.signed_in = signed_in
        self.email = email
        self.first_name = ""
        self.pending = None


class Posts:
    def __init__(self):
        self.bodies = []

    def __call__(self, url, data):
        self.bodies.append(json.loads(data))
        return b'{"number": "R-ABC123"}'


def _api(tmp_path, posts, *, signed_in=False, steps=None):
    log = tmp_path / "eggie.log"
    log.write_text("line one\n", encoding="utf-8")
    api = DesktopApi(FakeProvider(), InstallState(tmp_path / "s.json"), push=lambda e: None,
                     probe_fn=lambda provider: Readiness(),
                     steps_factory=lambda: steps or [],
                     cloud=(FakeAccount(signed_in), None),
                     events=EventSender("https://svc", {"os": "windows"}),
                     log_path=log, report_post=posts)
    return api, log


def test_preview_is_the_text_that_is_sent(tmp_path):
    posts = Posts()
    api, log = _api(tmp_path, posts)
    shown = api.report_preview("doctor", "all fine")["text"]
    log.write_text("line one\nlater line\n", encoding="utf-8")

    assert api.send_report(False, "") == {"ok": True, "number": "R-ABC123"}
    assert posts.bodies[0]["log"] == shown
    assert "session_id" not in posts.bodies[0]


def test_unticked_box_sends_no_email_even_when_signed_in(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts, signed_in=True)
    api.report_preview("doctor", "x")
    api.send_report(False, "typed@b.co")
    assert "email" not in posts.bodies[0]


def test_signed_in_sends_the_account_email_not_a_typed_one(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts, signed_in=True)
    api.report_preview("doctor", "x")
    api.send_report(True, "crafted@evil.co")
    assert posts.bodies[0]["email"] == "me@b.co"


def test_signed_out_typed_email_is_checked(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts)
    api.report_preview("doctor", "x")
    assert api.send_report(True, "nope") == {"ok": False, "reason": "bad_email"}
    assert posts.bodies == []
    assert api.send_report(True, " a@b.co ")["ok"]
    assert posts.bodies[0]["email"] == "a@b.co"


def test_step_and_code_only_on_install_screens(tmp_path):
    class Boom(RuntimeError):
        code = "vm_import_failed"

    def fail():
        raise Boom("no")

    posts = Posts()
    api, _ = _api(tmp_path, posts, steps=[Step("create_vm", fail)])
    api.start_install()
    api.jobs.join(timeout=5)

    api.report_preview("install:failed", "x")
    api.send_report(False, "")
    api.report_preview("doctor", "x")
    api.send_report(False, "")

    assert (posts.bodies[0]["step"], posts.bodies[0]["error_code"]) == ("create_vm", "vm_import_failed")
    assert "step" not in posts.bodies[1] and "error_code" not in posts.bodies[1]


def test_send_without_preview_or_twice(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts)
    assert api.send_report(False, "") == {"ok": False, "reason": "no_report"}
    api.report_preview("doctor", "x")
    assert api.send_report(False, "")["ok"]
    assert api.send_report(False, "") == {"ok": False, "reason": "no_report"}
    assert len(posts.bodies) == 1


def test_unknown_screen_is_refused_and_nothing_kept(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts)
    assert "doctor" in REPORT_SCREENS
    assert api.report_preview("home", "x") == {"ok": False}
    assert api.send_report(False, "") == {"ok": False, "reason": "no_report"}


def test_empty_report_is_not_kept(tmp_path):
    api, log = _api(tmp_path, Posts())
    log.write_text("", encoding="utf-8")
    assert api.report_preview("doctor", "") == {"ok": False}
    assert api.send_report(False, "") == {"ok": False, "reason": "no_report"}


def test_a_later_install_does_not_carry_the_earlier_failure(tmp_path):
    class Boom(RuntimeError):
        code = "vm_import_failed"

    def fail():
        raise Boom("no")

    posts = Posts()
    plans = iter([[Step("create_vm", fail)], [Step("create_vm", lambda: None)]])
    api, _ = _api(tmp_path, posts)
    api._steps_factory = lambda: next(plans)
    for _ in range(2):
        api.start_install()
        api.jobs.join(timeout=5)
    api.report_preview("install:failed", "x")
    api.send_report(False, "")
    assert "step" not in posts.bodies[0] and "error_code" not in posts.bodies[0]


def test_a_double_press_posts_once(tmp_path):
    import threading

    release, started = threading.Event(), threading.Event()
    bodies = []

    def post(url, data):
        bodies.append(data)
        started.set()
        release.wait(5)
        return b'{"number": "R-ABC123"}'

    api, _ = _api(tmp_path, post)
    api.report_preview("doctor", "x")
    first = []
    t = threading.Thread(target=lambda: first.append(api.send_report(False, "")))
    t.start()
    assert started.wait(5)
    assert api.send_report(False, "") == {"ok": False, "reason": "no_report"}
    release.set()
    t.join(5)
    assert first == [{"ok": True, "number": "R-ABC123"}] and len(bodies) == 1


def test_malformed_emails_are_refused_and_a_plain_one_is_accepted(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts)
    api.report_preview("doctor", "x")
    for bad in ("a@b..co", "a@.b.co", "a@b.co.", "a@b", "@b.co", "a@@b.co", "a" * 250 + "@b.co"):
        assert api.send_report(True, bad) == {"ok": False, "reason": "bad_email"}, bad
    assert posts.bodies == []
    assert api.send_report(True, "ana@example.com")["ok"]


def test_the_previewed_account_email_is_sent_even_after_signing_out(tmp_path):
    posts = Posts()
    api, _ = _api(tmp_path, posts, signed_in=True)
    api.report_preview("doctor", "x")
    api._account.signed_in = False
    api.send_report(True, "typed@b.co")
    assert posts.bodies[0]["email"] == "me@b.co"
