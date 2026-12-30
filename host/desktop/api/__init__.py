"""The only object JavaScript can reach.

Everything here is a security boundary, so the surface is a fixed list of
method names taking scalars. No path, command or URL arriving from JS is
passed to a shell, and nothing is eval'd. Slow work goes through
JobRegistry rather than blocking the thread that owns the window.

Thin on purpose: the decisions live in view.py, which is testable without a
window.

One class per area of the app, each in its own file, joined here. What they
share is set up in base.py.
"""
from __future__ import annotations

from .account import AccountApi
from .cloud import CloudApi
from .connect import ConnectApi
from .home import HomeApi
from .install import InstallApi
from .report import ReportApi
from .settings import SettingsApi
from .updates import UpdatesApi
from .vm import VmApi


class DesktopApi(HomeApi, AccountApi, CloudApi, ConnectApi, InstallApi, VmApi, UpdatesApi,
                 ReportApi, SettingsApi):
    pass
