"""Settings and quit."""
from __future__ import annotations

import logging
import threading

from .base import ApiBase

log = logging.getLogger(__name__)


class SettingsApi(ApiBase):
    def get_settings(self) -> dict:
        available = self._autostart_exe is not None
        signed_in = bool(self._account and self._account.signed_in)
        try:
            vm_exists = bool(self._provider.exists())
        except Exception:
            # Only hides Uninstall; there is nothing it could safely remove.
            vm_exists = False
        return {"autostart": available and self._desktop.autostart_enabled(self._autostart_exe),
                "autostart_available": available,
                "signed_in": signed_in, "email": self._account.email if signed_in else "",
                "vm_exists": vm_exists}

    def set_autostart(self, on: bool) -> dict:
        if self._autostart_exe is None:
            return {"ok": False, "error": "Only an installed Eggie can open when you sign in."}
        try:
            self._desktop.set_autostart(bool(on), self._autostart_exe)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "error": ""}

    def quit(self, force: bool) -> dict:
        if ((self.jobs.running() or self._setup_elsewhere())
                and not force and not self._quitting):
            return {"confirm": True}
        if not self._quitting:
            self._quitting = True
            # Not a job: JobRegistry runs one at a time, and Quit anyway must
            # work while an install still holds it.
            self._quit_thread = threading.Thread(target=self._stop_then_exit,
                                                 daemon=True, name="eggie-quit")
            self._quit_thread.start()
        return {"quitting": True}

    def _stop_then_exit(self) -> None:
        stopper = threading.Thread(target=self._stop_vm, daemon=True, name="eggie-stop")
        stopper.start()
        stopper.join(self._stop_timeout)
        if stopper.is_alive():
            log.warning("timed out stopping the virtual machine after %g s; quitting anyway",
                        self._stop_timeout)
        self._quit_app()

    def _stop_vm(self) -> None:
        try:
            if self._provider.running():
                self._provider.stop()
        except Exception as e:
            # A VM that will not stop must not leave an app that cannot close.
            log.warning("could not stop the virtual machine: %r", e)
