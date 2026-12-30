"""What every area of DesktopApi shares: the constructor and the state it sets up."""
from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

from host.core import constants
from host.core.cloud.account import NotSignedIn
from host.core.events import EventSender, error_code
from host.core.status import probe
from host.providers import codex_app

from ..jobs import JobRegistry
from ..settings import Settings
from ..telemetry import app_error, who

_FROZEN = object()
# Past WSL's own 30 s poweroff wait; a hung wsl.exe must not keep Quit from quitting.
QUIT_STOP_TIMEOUT = 60.0


class ApiBase:
    def __init__(self, provider, state, *, push,
                 probe_fn=probe, steps_factory=None,
                 client_factory=None, install_dir_factory=None, local_url=None,
                 app_update_fn=None, quit_app=None,
                 settings=None, autostart_exe=_FROZEN,
                 stop_timeout=QUIT_STOP_TIMEOUT, log_path=None, desktop=None,
                 events: EventSender | None = None, clock=time.monotonic,
                 cloud=None, sleep=time.sleep, open_url=None,
                 ui_dir=None, home=None, env=None, connector_factory=None,
                 report_post=None):
        self._provider = provider
        self._events = events or EventSender(None, {})
        self._clock = clock
        self._desktop = desktop
        self._state = state
        self._probe = probe_fn
        self._steps_factory = steps_factory
        self._client_factory = client_factory or self._default_client_factory
        self._install_dir_factory = install_dir_factory or self._default_install_dir
        self._push = push
        self.jobs = JobRegistry(push, on_crash=self._report_crash)
        self._local_url = local_url or (lambda: None)
        # (CloudAccount, CloudClient); None only for tests that need no account.
        self._account, self._cloud = cloud if cloud else (None, None)
        self._sleep = sleep
        # Looked up per call: __main__ wraps webbrowser.open to http(s) only.
        self._open_url = open_url or (lambda url: webbrowser.open(url))
        self._kitchens: list[dict] | None = None
        self._kitchens_error = ""
        self._just_signed_in = False
        # An eggie:// link's kitchen (links.py), held until Home can show its picker.
        self.linked = ""
        self._signup_shown = False
        self._sign_in_url = ""
        self._sign_in_method = ""
        self._vm_sign_in_url = ""
        # What 1d last offered, so start_checkout accepts only those picks.
        self._picks: dict[str, set[str]] = {}
        self._checkout: dict | None = None
        self._poller: threading.Thread | None = None
        self._sign_in_lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._own_setup = False
        self._declared = False
        self._app_update_fn = app_update_fn or self._default_app_update
        self._quit_app = quit_app or self._default_quit
        self._app_release = None
        self._app_check = None
        self._settings = settings or Settings(self._install_dir_factory().parent / "settings.json")
        if autostart_exe is _FROZEN:
            # A source checkout has no stable executable to register at login.
            autostart_exe = sys.executable if getattr(sys, "frozen", False) else None
        self._autostart_exe = autostart_exe
        self._quitting = False
        self._quit_thread = None
        self._runtime_update_tried = False
        self._runtime_update_error = ""
        self._stop_timeout = stop_timeout
        self._log_path = log_path
        self._report_post = report_post
        self._report: dict | None = None
        self._report_lock = threading.Lock()
        self._last_failure: tuple[str, str] | None = None
        self._ui_dir = Path(ui_dir) if ui_dir else Path(__file__).resolve().parents[1] / "ui"
        self._manifests: list | None = None
        # Where the connect steps write: the same files Connector uses.
        self._home = Path(home) if home else Path.home()
        self._env = os.environ if env is None else env
        self._ssh_config = self._home / ".ssh" / "config"
        self._claude_dir = self._home / ".claude"
        self._codex_home = codex_app.default_codex_home(self._env, self._home)
        self._connector_factory = connector_factory or self._default_connector
        self._connect_cancel = threading.Event()
        self._connect_url = ""

    @staticmethod
    def _default_client_factory(provider):
        from host.client import ApiClient

        return ApiClient.for_provider(provider)

    @staticmethod
    def _default_install_dir():
        from host.providers import default_install_dir

        return default_install_dir()

    def _default_connector(self, **kw):
        from host.core.connect.flow import Connector

        def cloud():
            if self._cloud is None:
                raise NotSignedIn()
            return self._cloud

        return Connector(cloud, self._provider, home=self._home, env=self._env,
                         computer_name=self._provider.computer_name(), **kw)

    def _default_app_update(self):
        from host.core import app_update
        candidates = (app_update.is_candidate(constants.APP_FULL_VERSION)
                      or self._env.get(app_update.CANDIDATES_ENV) == "1")
        return app_update.check(current=constants.APP_FULL_VERSION,
                                asset_name=self._provider.installer_asset,
                                candidates=candidates)

    @staticmethod
    def _default_quit():
        import webview
        webview.windows[0].destroy()

    def _report_crash(self, kind: str, exc: BaseException) -> None:
        app_error(self._events, f"{kind}/{error_code(exc)}", exc, **who())

    def _setup_elsewhere(self) -> bool:
        """`eggie setup --headless` is setting this computer up, not this window."""
        from host.core.install import setup_running

        return not self._own_setup and setup_running(self._install_dir_factory().parent)
