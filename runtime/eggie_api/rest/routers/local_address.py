from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter

from ..schemas import LocalAddressMode

if TYPE_CHECKING:
    from ...wiring import Services


def build(s: Services) -> APIRouter:
    router = APIRouter()

    @router.get("/local-address")
    def local_address() -> dict:
        return s.local_address.view()

    @router.put("/local-address")
    def set_local_address(body: LocalAddressMode) -> dict:
        return s.local_address.set_mode(body.mode)

    return router
