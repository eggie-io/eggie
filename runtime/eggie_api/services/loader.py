from __future__ import annotations

from pathlib import Path
from typing import Callable

import yaml

from .. import constants
from ..config import ApiConfig
from ..domain.detect import AmbiguousError
from ..domain.overlay import host_for
from ..domain.project import Project, load_project
from ..errors import BadRequest, EggieError, Invalid, NotFound
from ..infra.repos.projects import ProjectRepo


class ProjectLoader:
    """Reads a project's row and files; depends on no other service, so
    anything may hold one without a cycle."""

    def __init__(self, config: ApiConfig, projects: ProjectRepo):
        self._config = config
        self._projects = projects
        # Set on a site after Domains exists: it reads through this loader.
        self.primary_url: Callable[[str], str | None] | None = None
        # Set on a local VM: the domain to show in place of the project's own.
        self.shown_domain: Callable[[str], str] = lambda domain: domain

    def dir(self, project_id: str) -> Path:
        return Path(self._config.projects_root) / project_id

    def require(self, project_id: str) -> dict:
        row = self._projects.get(project_id)
        if row is None:
            raise NotFound("project_not_found", f"no project with id '{project_id}'")
        return row

    def parse_yaml(self, path: Path) -> dict:
        try:
            data = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError as e:
            # The parser already says where the mistake is; keep it on one line.
            raise Invalid("invalid_compose",
                          f"{path.name} is not valid YAML: {' '.join(str(e).split())}") from e
        if not isinstance(data, dict):
            raise Invalid("invalid_compose",
                          f"{path.name} must be a mapping, not a "
                          f"{type(data).__name__}")
        return data

    def compose(self, project_id: str) -> dict:
        path = self.dir(project_id) / constants.COMPOSE_FILE
        if not path.exists():
            raise BadRequest("compose_missing",
                             f"project '{project_id}' has no {constants.COMPOSE_FILE}")
        return self.parse_yaml(path)

    def load(self, project_id: str) -> Project:
        compose = self.compose(project_id)
        project_yml = self.dir(project_id) / ".eggie" / "project.yml"
        overrides = self.parse_yaml(project_yml) if project_yml.exists() else None
        try:
            return load_project(compose, overrides, project_id)
        except AmbiguousError as e:
            # The detector's message is already written for a human.
            raise Invalid("invalid_project", str(e)) from e
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            raise Invalid("invalid_project",
                          f"the project definition cannot be read: {e}") from e

    def urls_for(self, project: Project, domain: str) -> list[str]:
        shown = self.shown_domain(domain)
        urls = [self._config.public_url(host_for(project.id, web, shown))
                for web in project.webs]
        primary = self.primary_url(project.id) if urls and self.primary_url else None
        return [primary, *urls[1:]] if primary else urls

    def public_hosts(self, project_id: str) -> list[dict]:
        row = self._projects.get(project_id)
        if row is None:
            return []
        try:
            project = self.load(project_id)
        except EggieError:
            return []
        # The service routes to the project's own hostname whichever is shown.
        shown = self.shown_domain(row["domain"])
        return [{"service": web.service,
                 "hostname": host_for(project.id, web, row["domain"]),
                 "local_url": self._config.public_url(host_for(project.id, web, shown))}
                for web in project.webs]
