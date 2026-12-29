from __future__ import annotations

import logging
import socket
import threading
import time
from typing import Callable

from ..constants import NO_DNS_DOMAIN
from ..infra.repos.settings import SettingRepo

log = logging.getLogger("eggie.local_address")

AUTO, ALWAYS = "auto", "always"
_KEY = "local_address"
_INTERVAL = 30.0
_RETRY_AFTER = 2.0


class LocalAddress:
    """Which of a project's two addresses to show on this computer: the usual
    one, or the `.localhost` one that needs no DNS. Every project answers on
    both, so a change here never restarts anything."""

    def __init__(self, domain: str, settings: SettingRepo, *,
                 lookup: Callable[[str], str] | None = None, sleep=None):
        # Any name under the domain does: the record is a wildcard.
        self._name = f"eggie-check.{domain}"
        self._settings = settings
        self._lookup = lookup or socket.gethostbyname
        self._sleep = sleep or time.sleep
        self._blocked = False

    def shown_domain(self, domain: str) -> str:
        return NO_DNS_DOMAIN if self._no_dns() else domain

    def view(self) -> dict:
        return {"mode": self._mode(), "in_use": "localhost" if self._no_dns() else "dns"}

    def set_mode(self, mode: str) -> dict:
        self._settings.set(_KEY, mode)
        return self.view()

    def check(self) -> None:
        """The VM asks the computer's own DNS, so a name it cannot find is one
        the browser cannot find either."""
        blocked = not self._resolves()
        if blocked:
            # One lost packet must not change every address.
            self._sleep(_RETRY_AFTER)
            blocked = not self._resolves()
        if blocked != self._blocked:
            log.info("%s %s", self._name, "does not resolve; showing .localhost addresses"
                     if blocked else "resolves again; showing the usual addresses")
        self._blocked = blocked

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="eggie-local-address").start()

    def _loop(self) -> None:
        # On its own thread: with no network a lookup can hang for many
        # seconds, and requests only ever read the last answer.
        while True:
            try:
                self.check()
            except Exception:
                log.exception("checking the local address failed")
            self._sleep(_INTERVAL)

    def _resolves(self) -> bool:
        try:
            # Some filters answer 0.0.0.0 or their own page instead of refusing.
            return self._lookup(self._name) == "127.0.0.1"
        except OSError:
            return False

    def _mode(self) -> str:
        return self._settings.get(_KEY) or AUTO

    def _no_dns(self) -> bool:
        return self._blocked or self._mode() == ALWAYS
