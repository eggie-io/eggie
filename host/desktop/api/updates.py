"""Runtime updates and updates of the app itself."""
from __future__ import annotations

import threading

from host.core import constants

from ..jobs import JobBusy
from .base import ApiBase


class UpdatesApi(ApiBase):
    def start_runtime_update(self) -> dict:
        from host.core import install
        from host.core.runtime_update import follow_app

        def work(emit):
            emit({"type": "stage", "stage": "update"})
            follow_app(self._provider)
            try:
                install.connect_with_updates(self._provider)
            except Exception as e:
                # The next home() shows this: the probe's problem is empty
                # when the runtime answers but speaks an old API.
                self._runtime_update_error = f"{e}"
                raise
            return {"type": "done"}

        # Cleared before the worker can write a new one, so an earlier
        # attempt's error never outlives a clean retry; put back on JobBusy,
        # which also leaves `tried` alone so the update stays owed.
        previous, self._runtime_update_error = self._runtime_update_error, ""
        try:
            job = self.jobs.start("runtime_update", work)
        except JobBusy:
            self._runtime_update_error = previous
            raise
        self._runtime_update_tried = True
        return {"job": job}

    def start_app_update_check(self) -> None:
        """Once per launch, off the window's thread; announces a release so Home redraws."""
        def run():
            try:
                self._app_release = self._app_update_fn()
                if self._app_release:
                    self._push({"kind": "app_update", "type": "available",
                                "version": self._app_release.version})
            except Exception:
                # The Check for updates tile asks again and shows its error.
                pass

        self._app_check = threading.Thread(target=run, daemon=True)
        self._app_check.start()

    def check_app_update(self) -> dict:
        self._app_release = self._app_update_fn()
        return {"available": self._app_release.version if self._app_release else "",
                "app_version": constants.APP_FULL_VERSION}

    def start_app_update(self) -> dict:
        from host.core import download
        from host.core.images import Image

        release = self._app_release
        if release is None:
            return {"ok": False}
        dest = (self._install_dir_factory().parent / "cache"
                / self._provider.installer_asset(release.version))

        def work(emit):
            def on_progress(done, total):
                emit({"type": "progress", "done": done, "total": total})

            path = download.fetch(Image(release.url, release.sha256), dest,
                                  opener=download._default_opener, on_progress=on_progress)
            self._provider.launch_installer(path)
            # The installer may end this process before run() gets to flush.
            self._events.flush(2.0)
            self._quit_app()
            return {"type": "done"}

        return {"job": self.jobs.start("app_update", work), "version": release.version}
