from __future__ import annotations

import http.server
import threading

import pytest

from host.core.install import _default_http_get
from host.core.local_name import loopback_request, problem


def test_the_request_goes_to_this_computer_and_names_the_project():
    request = loopback_request("http://eggie-selftest.local.eggie.space:39080")
    assert request.full_url == "http://127.0.0.1:39080/"
    assert request.get_header("Host") == "eggie-selftest.local.eggie.space:39080"


def test_verify_needs_neither_dns_nor_the_system_proxy(monkeypatch):
    hosts = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hosts.append(self.headers["Host"])
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # `.invalid` never resolves, so only a loopback dial can answer.
        assert _default_http_get(f"http://shop.invalid:{server.server_port}") == 200
    finally:
        server.shutdown()
        server.server_close()
    assert hosts == [f"shop.invalid:{server.server_port}"]


def refused(name):
    raise OSError(11001, "getaddrinfo failed")


@pytest.mark.parametrize("lookup, said", [
    (lambda name: "127.0.0.1", ""),
    (lambda name: "0.0.0.0", "0.0.0.0"),
    (refused, "getaddrinfo failed"),
])
def test_only_an_answer_of_this_computer_is_no_problem(lookup, said):
    found = problem("local.eggie.space", lookup=lookup)
    assert (found == "") if not said else (said in found)
