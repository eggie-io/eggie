from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter

from ..schemas import PutOnGitHub

if TYPE_CHECKING:
    from ...wiring import Services


def build_console(s: Services) -> APIRouter:
    # Mounted only at /api: putting a project on GitHub is the user's action, not an agent's.
    router = APIRouter()

    @router.get("/projects/{project_id}/github")
    def github_name(project_id: str, name: str | None = None) -> dict:
        return s.github_publish.suggestion(project_id, name)

    @router.post("/projects/{project_id}/github", status_code=202)
    def github_publish(project_id: str, body: PutOnGitHub) -> dict:
        return s.github_publish.start(project_id, body.name)

    return router
