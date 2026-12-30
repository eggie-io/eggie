"""Build the provider, open the window, hand the loop to pywebview.

`webview.start()` owns the main thread for the life of the app, so this
module does nothing after calling it but stop the tray. Everything later runs
on other threads: bridge calls, jobs.py's worker, the tray, the single-instance
listener and the background VM start.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from . import log as logfile

log = logging.getLogger(__name__)

WINDOW_TITLE = "Eggie"
# The board's frames are 880x620. The OS draws the title bar, so that is the
# content size; min_size keeps the nine-row install panel from clipping.
WINDOW_SIZE = (880, 620)
MIN_SIZE = (800, 560)

WEBVIEW_MISSING = (
    "Eggie could not open its window because this computer is missing the "
    "Microsoft Edge WebView2 runtime.\n"
    "Install it from https://developer.microsoft.com/microsoft-edge/webview2/ "
    "and open Eggie again.\n"
    "In the meantime you can still set up Eggie by running: "
    "eggie setup --headless"
)


def ui_dir() -> Path:
    """Where the HTML lives, in a checkout and inside the frozen binary.

    `sys._MEIPASS` is PyInstaller's unpack directory. Reading it is an
    attribute check, not a platform check, so tests/test_no_platform_leak.py
    stays satisfied.
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "host" / "desktop" / "ui"
    return Path(__file__).resolve().parent / "ui"


def resource_dir() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "host" / "desktop" / "resources"
    return Path(__file__).resolve().parent / "resources"


def tray_icons():
    from host.core.provider import TrayIcons
    return TrayIcons(on_light=resource_dir() / "tray-on-light.ico",
                     on_dark=resource_dir() / "tray-on-dark.ico")


def _default_create(**kwargs):
    import webview
    return webview.create_window(**kwargs)


def _default_start(**kwargs):
    import webbrowser

    import webview

    from .shell import web_links_only

    # pywebview looks webbrowser.open up at call time, so this covers its
    # new-window handling on every backend.
    webbrowser.open = web_links_only(webbrowser.open)
    webview.start(**kwargs)


def run(provider, state, *, desktop, create=_default_create, start=_default_start,
        resumed: bool = False, background: bool = False, steps_factory=None,
        app_update_fn=None, settings=None, log_path=None, events=None,
        link: str = "") -> int:
    from .api import DesktopApi
    from .controller import Controller
    from .links import kitchen_from_link
    from .lifecycle import TRAY_ONLY, WINDOW, launch_mode
    from .settings import Settings
    from .shell import Shell, guarded
    from . import telemetry
    from host.core import constants
    from host.core.cloud.client import default_cloud
    from host.core.events import EventSender
    from host.providers import account_path, default_install_dir

    events = events or EventSender(None, {})

    if settings is None:
        settings = Settings(default_install_dir().parent / "settings.json")

    logfile.setup(log_path)
    log.info("Eggie %s starting (resumed=%s, background=%s)",
             constants.APP_FULL_VERSION, resumed, background)
    shell = Shell()
    controller = Controller(provider, desktop, settings, shell, push=shell.push)
    if not desktop.single_instance(controller.show, announce=not background, link=link,
                                   on_link=controller.follow_link):
        return 0
    try:
        telemetry.report_launch(events, settings, background=background,
                                late=desktop.login_launch_reported_late,
                                wait=controller.login_launched.wait)
    except Exception:
        log.warning("could not report the launch", exc_info=True)

    mode = launch_mode(resume=resumed, background=background, vm_exists=provider.exists)
    api = DesktopApi(provider, state, push=shell.push, steps_factory=steps_factory,
                     local_url=shell.local_url, app_update_fn=app_update_fn,
                     quit_app=controller.exit, settings=settings,
                     log_path=log_path, desktop=desktop, events=events,
                     cloud=default_cloud(account_path()),
                     ui_dir=ui_dir())
    # Surfaced by a later task: the install screen reads this to show
    # host.core.install.RESUME_NOTICE when RunOnce reopened the window.
    api.resumed = resumed
    controller.link_to = lambda kitchen: setattr(api, "linked", kitchen)
    api.linked = kitchen_from_link(link) or controller.early_link
    if api.linked:
        # A link asks for the window, even on a login launch.
        mode = WINDOW
    api.start_app_update_check()

    # Started before the window exists: a tray that cannot load (missing
    # import, icon) must not leave a windowless app with an unseen traceback.
    tray = None
    try:
        tray = desktop.tray(icons=tray_icons(), on_open=controller.show,
                             on_settings=lambda: controller.open_route("settings"),
                             on_quit=lambda: controller.open_route("quit"))
        tray.start()
    except Exception:
        log.exception("could not start the tray icon")
        tray = None
        mode = WINDOW
    if tray is not None:
        try:
            desktop.let_session_end_close(controller.allow_exit)
        except Exception as e:
            log.warning("could not watch for sign-out: %r", e)

    try:
        window = create(title=WINDOW_TITLE, url=str(ui_dir() / "index.html"),
                        js_api=None, width=WINDOW_SIZE[0],
                        height=WINDOW_SIZE[1], min_size=MIN_SIZE,
                        hidden=mode == TRAY_ONLY)
    except Exception as e:
        # Deliberately broad: a missing runtime surfaces differently on each
        # backend, and pywebview cannot be imported here to catch its own
        # type. The repr goes out too because this same handler catches
        # ordinary bugs -- without it, a typo'd kwarg reads to the user as
        # "install WebView2", which would not help and would not be true.
        log.error("%s\n(technical detail: %r)", WEBVIEW_MISSING, e)
        telemetry.app_error(events, "webview_unavailable", e, **telemetry.who())
        if tray is not None:
            tray.stop()
        events.flush(2.0)
        return 3

    shell.window = window
    controller.window = window
    window.expose(*guarded(api, shell))
    window.events.before_show += lambda: desktop.style_title_bar(window)
    if tray is not None:
        window.events.closing += controller.on_closing
        controller.tray = tray
    if mode == TRAY_ONLY:
        desktop.on_window_shown(False)
        controller.start_vm_in_background()
    elif not resumed and tray is not None:
        desktop.watch_login_launch(controller.on_login_launch)
    try:
        desktop.watch_links(controller.follow_link)
    except Exception:
        log.exception("could not watch for eggie:// links")
    try:
        desktop.allow_folder_picks()
    except Exception:
        log.exception("could not let the console pick folders")

    try:
        start(debug=False)
    finally:
        if tray is not None:
            tray.stop()
        events.flush(2.0)
    return 0


def main(argv: list[str] | None = None) -> int:
    from host.core import constants
    from host.core.install import VERIFY_TEMPLATE, InstallState, default_steps
    from host.providers import default_install_dir, get_desktop, get_provider

    from .telemetry import start_sender

    parser = argparse.ArgumentParser(prog="eggie-desktop")
    # Written by provider.register_resume() into Windows RunOnce. The flag
    # must keep working or a restarted machine never finishes setup.
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--background", action="store_true")
    # An eggie:// link; the installer registers the app as its handler.
    parser.add_argument("--open", default="")
    args = parser.parse_args(argv)

    root = default_install_dir().parent
    state = InstallState(root / "install-state.json")
    provider = get_provider()

    # Mirrors host.cli.setup's build_steps exactly: launching this module
    # directly and launching it via `eggie setup` must install identically.
    def build_steps():
        return default_steps(
            provider,
            cache_dir=root / "cache",
            template_dir=VERIFY_TEMPLATE,
            domain=constants.DEFAULT_DOMAIN,
            exe_path=sys.executable,
            reopen_after_dead_end=not args.resume,
        )

    desktop = get_desktop()
    return run(provider, state, desktop=desktop, steps_factory=build_steps,
               resumed=args.resume, background=args.background, link=args.open,
               log_path=logfile.log_file(root),
               events=start_sender(desktop, frozen=getattr(sys, "frozen", False),
                                   env=os.environ))


if __name__ == "__main__":
    raise SystemExit(main())
