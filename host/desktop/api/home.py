"""What Home draws, and the way from it into the projects console."""
from __future__ import annotations

from urllib.parse import quote

from host.core import constants
from host.core.runtime_update import move_for

from ..view import home_view, local_card, local_repair, route_for, screen_for
from .base import ApiBase


class HomeApi(ApiBase):
    def home(self) -> dict:
        """Not idempotent: the first call after a resume consumes the flag.

        `resumed` is one-shot. RunOnce relaunches the app with `--resume`
        after a restart, and the first screen consumes that to continue the
        install. Left set, every later refresh() would start the install
        again -- and since most steps are always_run, that is a full
        re-install loop with no way back to Home.
        """
        readiness = self._probe(self._provider)
        if readiness.vm_reachable and not self._declared:
            from host.core.runtime_update import declare_supported
            try:
                self._declared = declare_supported(self._provider)
            except Exception:
                # A hung VM surfaces through the probe on the next refresh.
                pass
        route, state = route_for(readiness)
        resumed = getattr(self, "resumed", False)
        self.resumed = False
        signed_in = self._account is None or self._account.signed_in
        setting_up = self._setup_elsewhere()
        screen = screen_for(signed_in=signed_in, setting_up=setting_up,
                            pending_sign_in=bool(self._account and self._account.pending),
                            kitchens=[] if self._account is None else self._kitchens,
                            kitchens_error=self._kitchens_error,
                            vm_exists=readiness.vm_exists,
                            route=route, state=state, resumed=resumed,
                            just_signed_in=self._just_signed_in,
                            update_tried=self._runtime_update_tried,
                            linked=self.linked,
                            runtime_move=move_for(readiness.runtime_version or "",
                                                  readiness.runtime_by_app) is not None)
        # Half-way through that setup the VM looks broken; its buttons would stop it.
        local = "setting_up" if setting_up else local_card(route, state)
        repair = None if setting_up else local_repair(
            route, self._runtime_update_error, readiness.problem)
        if signed_in and screen.action != "load_kitchens":
            # Held until the kitchen list is in, or the first load would eat it.
            self._just_signed_in = False
            self.linked = ""
        return {
            "screen": screen.name,
            "action": screen.action,
            "message": screen.message,
            "signed_in": signed_in,
            "email": self._account.email if self._account else "",
            "home": home_view(self._kitchens, self._kitchens_error, local,
                              readiness.vm_exists, agents=self._agent_chips(local),
                              repair=repair),
            "kitchen_id": screen.message if screen.name == "connect" else "",
            "route": route,
            "state": state,
            "app_version": constants.APP_FULL_VERSION,
            "runtime_version": readiness.runtime_version or "",
            "problem": readiness.problem,
            # The install screen's notice explains why the window reopened
            # by itself after the restart.
            "resumed": resumed,
            "app_update": self._app_release.version if self._app_release else "",
        }

    def enter_console(self) -> dict:
        if self.jobs.running():
            # Leaving the local UI now would strand the job's events.
            return {"ok": False, "message": "Wait for the current job to finish first."}
        try:
            code = self._client_factory(self._provider).handoff_code()
        except Exception as e:
            # Never load the console without a code: its signed-out screen
            # sends the user to the desktop app they are already in.
            return {"ok": False, "message": f"{e}"}
        url = f"http://localhost:{constants.EDGE_PORT}/#handoff={code}"
        home = self._local_url()
        if home:
            # The console's Home button comes back here.
            url += f"&home={quote(home, safe='')}"
        if self._events.enabled:
            # The console sends its own onboarding events under this session.
            context = self._events.context
            for key, value in (("sid", self._events.session_id),
                               ("app", context["app_version"]), ("os", context["os"]),
                               ("osv", context["os_version"]), ("arch", context["arch"])):
                url += f"&{key}={quote(value, safe='')}"
        # The page navigates itself: pywebview resolves this call's promise
        # with evaluate_js after we return, and a page loaded meanwhile lacks
        # the callback.
        return {"ok": True, "url": url}
