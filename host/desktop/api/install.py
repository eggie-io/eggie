"""Setting this computer up: install, restart, repair, Doctor and uninstall."""
from __future__ import annotations

import logging
import sys

from host.core.events import error_code, failure_reason
from host.core.provider import ProviderError

from ..lifecycle import turn_on_autostart_once
from ..telemetry import report_local_name, who
from ..view import progress_event, rows_for, terminal_event
from ..vm_sign_in import sign_in_vm
from .base import ApiBase

log = logging.getLogger(__name__)


class InstallApi(ApiBase):
    def start_install(self) -> dict:
        from host.core.install import (DeadEnd, InstallError, Progress, RebootRequired,
                                       SetupRunning, run_install, setup_lock)

        # A fresh list per run: the steps close over provider state
        # (provider.rootfs is assigned while the list is built), so re-running
        # a list built for an earlier run installs against stale bindings.
        if self._setup_elsewhere():
            return {"busy": True}
        steps = self._steps_factory()

        def work(emit):
            try:
                with setup_lock(self._install_dir_factory().parent):
                    self._own_setup = True
                    try:
                        return install(emit)
                    finally:
                        self._own_setup = False
            except SetupRunning as e:
                # `eggie setup --headless` started between the look above and here.
                emit(progress_event(Progress(steps[0].name, "failed", str(e))))
                return terminal_event(InstallError(steps[0].name, str(e)))

        def install(emit):
            def report(progress):
                if progress.status == "done" and progress.step == "connect":
                    self._sign_in_vm_during_install(emit, progress)
                    return
                emit(progress_event(progress))

            self._last_failure = None
            self._events.send("env_setup_started")
            started = self._clock()
            try:
                run_install(steps, self._state, report)
            except Exception as e:
                learned = self._provider.take_setup_telemetry()
                if isinstance(e, (InstallError, DeadEnd)):
                    step = e.step if isinstance(e, InstallError) else "preflight"
                    self._last_failure = (step, error_code(e))
                    self._events.send("env_setup_step_failed", {
                        "step": step, "error_code": error_code(e),
                        "reason": failure_reason(e, **who()), **learned})
                elif not isinstance(e, RebootRequired):
                    self._report_crash("install", e)
                return terminal_event(e)
            self._events.send("env_setup_succeeded",
                              {"duration_sec": int(self._clock() - started),
                               **self._provider.take_setup_telemetry()})
            report_local_name(self._events)
            try:
                turn_on_autostart_once(
                    self._settings, available=self._autostart_exe is not None,
                    enable=lambda: self._desktop.set_autostart(True, self._autostart_exe))
            except Exception as e:
                # The VM is installed; an unsaved flag is not a failed install.
                log.warning("could not record turning on open at login: %r", e)
            return terminal_event(None)

        job_id = self.jobs.start("install", work)
        return {"job": job_id, "rows": rows_for(steps)}

    def _sign_in_vm_during_install(self, emit, done) -> None:
        from host.core.install import Progress

        def waiting():
            emit({**progress_event(Progress("connect", "running", "Press Approve in your browser")),
                  "reopen": bool(self._vm_sign_in_url)})

        def opened(url):
            self._vm_sign_in_url = url
            self._open_url(url)

        try:
            outcome = sign_in_vm(self._client_factory(self._provider),
                                 open_url=opened, sleep=self._sleep,
                                 monotonic=self._clock, on_waiting=waiting)
            if outcome != "signed_in":
                log.warning("the VM's own sign-in ended: %s", outcome)
        except Exception as e:
            log.warning("the VM's own sign-in failed: %r", e)
        self._vm_sign_in_url = ""
        emit(progress_event(done))

    def open_vm_sign_in_page(self) -> dict:
        if not self._vm_sign_in_url:
            return {"ok": False}
        self._open_url(self._vm_sign_in_url)
        return {"ok": True}

    def open_help(self, code: str) -> dict:
        from host.core.install import help_url

        url = help_url(code)
        if not url:
            return {"ok": False}
        self._open_url(url)
        return {"ok": True}

    def reboot_now(self) -> dict:
        # Order matters and is pinned by a test: a machine that goes down
        # before RunOnce is written never comes back to setup.
        self._provider.register_resume(sys.executable)
        self._provider.reboot()
        return {"ok": True}

    def reset_install(self) -> dict:
        """Forget every recorded step so the next run starts from preflight."""
        self._state.clear()
        return {"ok": True}

    def start_repair(self) -> dict:
        from host.core import install
        from host.core.bootstrap import bootstrap

        def work(emit):
            emit({"type": "stage", "stage": "bootstrap"})
            bootstrap(self._provider, repair=True)
            emit({"type": "stage", "stage": "connect"})
            install.connect_with_updates(self._provider)
            return {"type": "done"}

        return {"job": self.jobs.start("repair", work)}

    def doctor(self) -> dict:
        from host.core.diagnose import render_diagnosis

        diagnosis = self._provider.preflight()
        # Rendered by host/core so the modal shows exactly what `eggie doctor`
        # prints -- one wording for the user to read out to whoever helps them.
        text = render_diagnosis(diagnosis)
        if self._log_path is not None:
            text += f"\nLog file: {self._log_path}"
        return {"ok": diagnosis.ok, "text": text}

    def start_uninstall(self, purge: bool) -> dict:
        from host.core.install import remove_downloads, remove_vm_data

        def work(emit):
            # Lima refuses to delete a running instance, and its raw error
            # ("expected status `Stopped`, got `Running`") tells the user nothing.
            if self._provider.running():
                raise ProviderError("vm_running", "Stop the kitchen before uninstalling Eggie.")
            self._provider.destroy()
            install_dir = self._install_dir_factory()
            remove_vm_data(install_dir.parent, install_dir)
            # Purge is the app's second confirmation level (the design board's
            # "Also delete downloads and settings" checkbox), not a gate like
            # cli.uninstall's --purge -- the modal is the confirmation here.
            if purge:
                remove_downloads(install_dir.parent)
            return {"type": "done"}

        return {"job": self.jobs.start("uninstall", work)}
