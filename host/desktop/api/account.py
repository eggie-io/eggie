"""The Eggie account: sign-in, sign-out and the account's kitchens."""
from __future__ import annotations

import logging
import threading
import time
from urllib.parse import quote, urlsplit

from host.client import ApiError, ApiUnavailableError
from host.core.cloud.account import NotSignedIn
from host.core.cloud.client import web_app_url

from .base import ApiBase

log = logging.getLogger(__name__)


class AccountApi(ApiBase):
    def load_kitchens(self) -> dict:
        if self._cloud is None:
            return {"ok": False}
        try:
            self._kitchens = self._cloud.instances()
            self._kitchens_error = ""
        except NotSignedIn:
            self._kitchens = None
            self._kitchens_error = ""
            return {"ok": False}
        except ApiUnavailableError:
            self._kitchens_error = "Can't reach Eggie right now."
            return {"ok": False}
        except ApiError as e:
            self._kitchens_error = str(e)
            return {"ok": False}
        return {"ok": True}

    def account_screen_shown(self) -> None:
        if not self._signup_shown:
            self._signup_shown = True
            self._events.send("signup_screen_shown")

    def signed_in(self) -> bool:
        """`eggie login` signs in on the same file; the account screens watch for it."""
        if self._account is None:
            return False
        # Never between the poller's file write and its flags, or Home draws without them.
        with self._poll_lock:
            found = self._account.signed_in
            if found:
                # The window's own code would keep polling and could sign in a second device.
                self._account.drop_pending()
        return found

    def start_sign_in(self, mode: str) -> dict:
        if self._account is None or mode not in ("create", "existing"):
            return {"ok": False, "message": "Can't sign in from here."}
        # Both buttons may press at once; one code, and the poller can't exit past a fresh one.
        with self._sign_in_lock:
            fresh = self._account.pending is None
            try:
                sign_in = self._account.start()
            except (ApiError, ApiUnavailableError) as e:
                message = ("Can't reach Eggie right now."
                           if isinstance(e, ApiUnavailableError) else str(e))
                return {"ok": False, "message": message}
            if self._poller is None or not self._poller.is_alive():
                self._poller = threading.Thread(target=self._poll_sign_in, daemon=True,
                                                name="eggie-sign-in")
                self._poller.start()
        if mode == "create":
            target = urlsplit(sign_in.url)
            path = target.path + (f"?{target.query}" if target.query else "")
            url = f"{web_app_url()}/signup?redirect={quote(path, safe='')}"
        else:
            url = sign_in.url
        self._sign_in_url = url
        # A reload re-asks with "existing" for the same code; the button that minted it wins.
        # The service's events name the new-account method "new".
        if fresh:
            self._sign_in_method = "new" if mode == "create" else "existing"
            self._events.send("signup_started", {"method": self._sign_in_method})
        return {"ok": True, "url": url, "user_code": sign_in.user_code,
                "expires_in": max(0, int(sign_in.expires_at - time.time()))}

    def _poll_sign_in(self) -> None:
        while True:
            with self._sign_in_lock:
                sign_in = self._account.pending
                if sign_in is None:
                    self._poller = None
                    return
            self._sleep(sign_in.interval)
            with self._poll_lock:
                try:
                    outcome = self._account.poll_once()
                except Exception:
                    # A transient failure must not leave the account screen waiting forever.
                    log.warning("sign-in poll failed", exc_info=True)
                    continue
                if outcome == "pending":
                    continue
                if outcome == "signed_in":
                    self._kitchens, self._kitchens_error = None, ""
                    self._just_signed_in = True
                    self._events.send("signup_completed", {"method": self._sign_in_method})
            self._push({"kind": "account", "type": outcome})

    def place_chosen(self, place: str) -> None:
        if place in ("cloud", "computer"):
            self._events.send("place_chosen", {"place": place})

    def open_sign_in_page(self) -> dict:
        if not self._sign_in_url:
            return {"ok": False}
        self._open_url(self._sign_in_url)
        return {"ok": True}

    def sign_out(self) -> dict:
        if self._account is not None:
            self._account.sign_out()
        self._kitchens, self._kitchens_error = None, ""
        self._just_signed_in = False
        self._checkout, self._picks = None, {}
        self._connect_url = self._sign_in_url = ""
        return {"ok": True}
