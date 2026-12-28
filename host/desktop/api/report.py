"""Send report: the cleaned text the dialog shows, and posting it on the press."""
from __future__ import annotations

import re

from host.core import report

from ..telemetry import who
from ..view import REPORT_SCREENS
from .base import ApiBase

_EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")


def _valid_email(email: str) -> bool:
    return len(email) <= 254 and _EMAIL.fullmatch(email) is not None


class ReportApi(ApiBase):
    def report_preview(self, screen: str, text: str) -> dict:
        if screen not in REPORT_SCREENS:
            return {"ok": False}
        body = report.build(text, report.log_tail(self._log_path), **who())
        if not body.strip():
            return {"ok": False}
        step, code = self._last_failure or ("", "")
        signed_in = bool(self._account and self._account.signed_in)
        with self._report_lock:
            self._report = {"screen": screen, "text": body, "step": step, "error_code": code,
                            "signed_in": signed_in,
                            "email": self._account.email if signed_in else ""}
        return {"ok": True, "text": body, "signed_in": signed_in,
                "email": self._account.email if signed_in else ""}

    def send_report(self, share_email: bool, typed_email: str) -> dict:
        # Taken before the slow post so a second press finds nothing to send.
        with self._report_lock:
            kept, self._report = self._report, None
        if kept is None:
            return {"ok": False, "reason": "no_report"}
        try:
            return self._post_report(kept, share_email, typed_email)
        except BaseException:
            self._restore_report(kept)
            raise

    def _restore_report(self, kept: dict) -> None:
        with self._report_lock:
            if self._report is None:
                self._report = kept

    def _post_report(self, kept: dict, share_email: bool, typed_email: str) -> dict:
        email = ""
        if share_email:
            if kept["signed_in"]:
                email = kept["email"]
            else:
                email = str(typed_email).strip()
                if not _valid_email(email):
                    self._restore_report(kept)
                    return {"ok": False, "reason": "bad_email"}
        body = {"context": self._events.context, "screen": kept["screen"], "log": kept["text"]}
        if kept["screen"].startswith("install:"):
            if kept["step"]:
                body["step"] = kept["step"]
            if kept["error_code"]:
                body["error_code"] = kept["error_code"]
        if email:
            body["email"] = email
        try:
            number = report.send(self._events.base, body, post=self._report_post)
        except report.ReportNotSent as e:
            self._restore_report(kept)
            return {"ok": False, "reason": e.reason}
        return {"ok": True, "number": number}
