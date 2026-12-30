"""Windows 11 title bar colours through DWM, matching the page's tokens."""
from __future__ import annotations

import logging
from typing import Callable

log = logging.getLogger(__name__)

# Held equal to the --raised, --ink-2 and --line tokens in desktop/ui/shared/tokens.css.
COLORS = {
    "light": {"caption": "#f8f9fb", "text": "#5d5a6b", "border": "#e3e5eb"},
    "dark": {"caption": "#1a1727", "text": "#b8b4c8", "border": "#2f2a40"},
}

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36


def colorref(hex_colour: str) -> int:
    # COLORREF is 0x00BBGGRR, the reverse of CSS order.
    h = hex_colour.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply(hwnd: int, dark: bool, set_attribute: Callable[[int, int, int], None]) -> None:
    colors = COLORS["dark" if dark else "light"]
    attributes = (
        (DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0),
        (DWMWA_BORDER_COLOR, colorref(colors["border"])),
        (DWMWA_CAPTION_COLOR, colorref(colors["caption"])),
        (DWMWA_TEXT_COLOR, colorref(colors["text"])),
    )
    for attr, value in attributes:
        # Windows 10 knows only the dark-mode flag; the colour attributes
        # fail there and must not block it.
        try:
            set_attribute(hwnd, attr, value)
        except Exception as e:
            log.warning("title bar attribute %d not applied: %r", attr, e)


def dwm_set_attribute(hwnd: int, attr: int, value: int) -> None:
    import ctypes
    c_value = ctypes.c_int(value)
    hresult = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        hwnd, attr, ctypes.byref(c_value), ctypes.sizeof(c_value))
    if hresult != 0:
        raise OSError(f"DwmSetWindowAttribute({attr}) failed: HRESULT {hresult & 0xFFFFFFFF:#x}")

