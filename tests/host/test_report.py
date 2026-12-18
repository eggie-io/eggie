from __future__ import annotations

import json
import urllib.error
from http.client import RemoteDisconnected

import pytest

from host.core.report import MAX_LOG_BYTES, ReportNotSent, build, log_tail, send

WHO = {"home": r"C:\Users\Ana Maria", "user": "ana", "host": "ana-pc"}


def test_build_keeps_lines_and_removes_personal_details():
    screen = "Setup\x00 failed\nfile C:\\Users\\Ana Maria\\x\nmail ana@example.com"
    log = ("a C:\\\\Users\\\\Ana Maria\\\\x\nb /mnt/c/Users/Ana Maria/x\n"
           "c ana-pc says\x00 hi\nd user ana here")
    out = build(screen, log, **WHO)
    for secret in ("Ana", "Maria", "ana@example.com", "ana-pc", "ana"):
        assert secret not in out
    for marker in ("~", "<email>", "<computer>", "<user>"):
        assert marker in out
    assert "\x00" not in out
    assert out.count("\n") == screen.count("\n") + log.count("\n") + 3


def test_build_removes_a_name_split_by_a_nul():
    out = build("at C:\\Users\\Ana\x00 Maria\\x", "", **WHO)
    assert "Maria" not in out and "\x00" not in out


def test_build_cuts_from_the_start_and_keeps_the_end():
    log = ("x" * 99 + "\n") * 1024 + "CAUSE"
    out = build("screen text", log, **WHO)
    assert len(out.encode("utf-8")) <= MAX_LOG_BYTES
    assert out.startswith("screen text") and out.endswith("CAUSE")


def test_log_tail_takes_the_last_lines_and_survives_a_missing_file(tmp_path):
    f = tmp_path / "eggie.log"
    f.write_text("\n".join(f"line {i}" for i in range(1, 501)), encoding="utf-8")
    tail = log_tail(f).splitlines()
    assert len(tail) == 200 and tail[-1] == "line 500"
    assert log_tail(tmp_path / "nope.log") == ""


def test_send_maps_failures_to_reasons():
    def failing(exc):
        def post(url, data):
            raise exc
        return post

    def http(code):
        return urllib.error.HTTPError("u", code, "x", {}, None)

    cases = [(failing(http(429)), "too_many"), (failing(http(500)), "refused"),
             (failing(urllib.error.URLError("down")), "offline"),
             (failing(TimeoutError()), "offline"),
             (failing(RemoteDisconnected("x")), "offline")]
    for post, reason in cases:
        with pytest.raises(ReportNotSent) as err:
            send("https://s", {"log": "x"}, post=post)
        assert err.value.reason == reason
    with pytest.raises(ReportNotSent) as err:
        send(None, {"log": "x"})
    assert err.value.reason == "not_set_up"


def test_send_posts_the_body_and_returns_the_number():
    seen = {}

    def post(url, data):
        seen.update(url=url, body=json.loads(data))
        return b'{"number": "R-ABC123"}'

    assert send("https://s", {"log": "é"}, post=post) == "R-ABC123"
    assert seen["url"] == "https://s/v1/desktop-reports"


def test_a_folder_name_with_spaces_under_home_does_not_survive():
    out = build(r"in C:\Users\Ana Maria\Documents\Acme Secret Project\site", "", **WHO)
    assert "Acme" not in out and "Secret" not in out and "site" not in out
    assert "~/<path>" in out


def test_home_relative_paths_on_unix_lose_their_tail():
    who = {"home": "/Users/ana", "user": "ana", "host": "ana-mac"}
    out = build("open /Users/ana/Projects/acme/src now\nnext line", "", **who)
    assert "acme" not in out and "next line" in out


def test_a_home_is_removed_at_any_escape_depth_or_with_a_nbsp():
    deep = "C:\\\\\\\\Users\\\\\\\\Ana Maria\\\\\\\\x"
    nbsp = "C:\\Users\\Ana\u00a0Maria\\x and C:/Users/Ana%20Maria/y"
    out = build(deep, nbsp, **WHO)
    assert "Maria" not in out and "Ana" not in out


def test_unc_paths_are_removed():
    out = build(r"copy \\fileserver\share\Acme\plan.txt failed", "", **WHO)
    assert "fileserver" not in out and "Acme" not in out and "<path>" in out


def test_kitchen_host_names_are_removed():
    out = build("", "key sync ping to sunny-pie-42.eggie.app failed", **WHO)
    assert "sunny" not in out and "<kitchen>.eggie.app" in out


def test_report_posts_with_the_bundled_tls_context(monkeypatch):
    from host.core import report, tls

    seen = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, *, timeout, context=None):
        seen.append(context)
        return Resp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    report._http_post("https://example.invalid/x", b"{}")
    assert seen == [tls.context()]
