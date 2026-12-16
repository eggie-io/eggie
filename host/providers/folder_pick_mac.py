"""Folder picks in the macOS window, for the console's <input webkitdirectory>.

pywebview answers every WKWebView open panel with a files-only NSOpenPanel and
ignores WKOpenPanelParameters.allowsDirectories, so no folder could be chosen.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

_OPEN_PANEL = "webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_"


def allow_folder_picks() -> None:
    import objc
    from AppKit import NSModalResponseOK, NSOpenPanel
    from webview.platforms.cocoa import BrowserView

    delegate = BrowserView.BrowserDelegate
    original = getattr(delegate, _OPEN_PANEL)
    # The Python function itself: calling the selector after the swap below
    # could dispatch back into the replacement.
    pywebview_panel = original.callable

    def open_panel(self, webview, params, frame, handler):
        if not params.allowsDirectories():
            pywebview_panel(self, webview, params, frame, handler)
            return
        # WebKit walks the chosen folder itself, as it does for a drop.
        # The handler must run exactly once: WebKit raises on one left uncalled.
        try:
            panel = NSOpenPanel.openPanel()
            panel.setCanChooseDirectories_(True)
            panel.setCanChooseFiles_(False)
            panel.setAllowsMultipleSelection_(params.allowsMultipleSelection())
            urls = panel.URLs() if panel.runModal() == NSModalResponseOK else None
        except Exception:
            log.exception("the folder panel failed")
            urls = None
        handler(urls)

    objc.classAddMethods(delegate, [
        objc.selector(open_panel, selector=original.selector, signature=original.signature),
    ])
