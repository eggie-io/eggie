"""When the desktop app says it launched, and what an uncaught error sends."""
from __future__ import annotations

import re
import sys
import threading

import pytest

from host.core.events import EventSender
from host.desktop.settings import FIRST_LAUNCH_SENT, Settings
from host.desktop.telemetry import install_hooks, report_launch


def _never(timeout):
    raise AssertionError("must not wait")


def _launch(events, settings, **kwargs):
    thread = report_launch(events.sender, settings, **kwargs)
    if thread is not None:
        thread.join(5)


def test_first_launch_is_sent_once_then_launches_follow(tmp_path, events):
    settings = Settings(tmp_path / "settings.json")
    _launch(events, settings, background=False, late=False, wait=_never)
    _launch(events, settings, background=False, late=False, wait=_never)
    assert events.sent() == [("app_first_launch", {}), ("app_launch", {"background": False})]
    assert settings.get(FIRST_LAUNCH_SENT)


def test_a_first_launch_is_never_held_for_the_login_signal(tmp_path, events):
    waited = []
    _launch(events, Settings(tmp_path / "settings.json"), background=False, late=True,
            wait=lambda timeout: waited.append(timeout) or True)
    assert events.sent() == [("app_first_launch", {})]
    assert waited == []


def _seen(tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings.set(FIRST_LAUNCH_SENT, True)
    return settings


def test_mac_waits_for_the_login_signal(tmp_path, events):
    waited = []
    _launch(events, _seen(tmp_path), background=False, late=True,
            wait=lambda timeout: waited.append(timeout) or True)
    assert events.sent() == [("app_launch", {"background": True})]
    assert waited == [10.0]


def test_mac_without_the_signal_is_a_normal_launch(tmp_path, events):
    _launch(events, _seen(tmp_path), background=False, late=True, wait=lambda timeout: False)
    assert events.sent() == [("app_launch", {"background": False})]


def test_a_known_background_launch_is_not_held(tmp_path, events):
    _launch(events, _seen(tmp_path), background=True, late=True, wait=_never)
    assert events.sent() == [("app_launch", {"background": True})]


def test_a_run_that_sends_nothing_leaves_the_first_launch_owed(tmp_path):
    # A source run on the same machine must not use up the installed app's first launch.
    settings = Settings(tmp_path / "settings.json")
    report_launch(EventSender(None, {}), settings, background=False, late=False, wait=_never)
    assert not settings.get(FIRST_LAUNCH_SENT)


def test_an_uncaught_thread_error_is_sent_and_still_reaches_the_old_hook(monkeypatch, events):
    seen = []
    monkeypatch.setattr(threading, "excepthook", lambda args: seen.append(args.exc_value))
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    install_hooks(events.sender, home="/home/ana", user="ana")

    def boom():
        raise OSError("cannot read /home/ana/.eggie/x")

    thread = threading.Thread(target=boom)
    thread.start()
    thread.join(5)

    [(name, body)] = events.sent()
    assert (name, body["error_code"], body["message"]) == (
        "app_error", "uncaught", "OSError: cannot read ~/.eggie/x")
    assert re.fullmatch(r"[\w.<>]+\.boom:\d+", body["where"])
    assert isinstance(seen[0], OSError)


class JavascriptException(Exception):
    """Stands in for webview.errors.JavascriptException, which carries the JS error as a dict."""


def _raise_in_thread(exc):
    def run():
        raise exc

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(5)


@pytest.mark.parametrize("js_message", [
    # V8 (WebView2)
    "window.pywebview._returnValuesCallbacks.catalog.4719305 is not a function",
    # JavaScriptCore (WKWebView) quotes the source text
    'window.pywebview._returnValuesCallbacks["catalog"]["4719305"] is not a function. '
    "(In 'window.pywebview._returnValuesCallbacks[\"catalog\"][\"4719305\"]({value: 1})', "
    "'window.pywebview._returnValuesCallbacks[\"catalog\"][\"4719305\"]' is undefined)",
])
def test_a_bridge_reply_lost_to_a_page_load_is_not_reported_as_uncaught(monkeypatch, events,
                                                                        js_message):
    # pywebview answers a JS call with evaluate_js; a page loaded meanwhile no longer holds the id.
    seen = []
    monkeypatch.setattr(threading, "excepthook", lambda args: seen.append(args.exc_value))
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    install_hooks(events.sender, home="/home/ana", user="ana")

    _raise_in_thread(JavascriptException({"name": "TypeError", "message": js_message}))

    assert events.sent() == [("app_error", {"error_code": "bridge_reply_lost",
                                            "message": "catalog"})]
    assert seen == []


def test_any_other_javascript_error_is_still_reported_as_uncaught(monkeypatch, events):
    seen = []
    monkeypatch.setattr(threading, "excepthook", lambda args: seen.append(args.exc_value))
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    install_hooks(events.sender, home="/home/ana", user="ana")

    _raise_in_thread(JavascriptException({"name": "TypeError", "message": "x is not a function"}))

    assert [body["error_code"] for _, body in events.sent()] == ["uncaught"]
    assert len(seen) == 1


def test_an_uncaught_main_thread_error_is_delivered_before_the_hook_returns(monkeypatch):
    import time
    bodies = []

    def slow_post(url, body):
        time.sleep(0.1)
        bodies.append(body)

    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    sender = EventSender("http://s/api", {}, post=slow_post)
    install_hooks(sender, home="/home/ana", user="ana")
    sys.excepthook(ValueError, ValueError("x"), None)
    assert len(bodies) == 1 and b"app_error" in bodies[0]
