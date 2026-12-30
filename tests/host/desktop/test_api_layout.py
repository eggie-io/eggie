"""DesktopApi is one class joined from a class per area; this pins what joining can break."""
from __future__ import annotations

from host.desktop.api import DesktopApi


def test_no_method_is_defined_by_two_areas():
    # A repeated name is silently won by whichever area comes first.
    seen = {}
    for area in DesktopApi.__mro__[1:-1]:
        for name, value in vars(area).items():
            if callable(value):
                assert name not in seen, f"{name}: {seen[name]} and {area.__name__}"
                seen[name] = area.__name__
    assert len(seen) > 50
