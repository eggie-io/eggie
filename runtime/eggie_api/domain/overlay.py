from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from .detect import WebSpec
from .. import constants


def host_for(project_id: str, web: WebSpec, domain: str) -> str:
    # One label under the domain: a site's wildcard certificate covers
    # `*.<domain>` only. `--` rather than `-`: slugs can contain single
    # hyphens, so `web-bar` could be a project of its own. Project ids and
    # subdomains are both slugs, which never contain `--`.
    if web.subdomain and domain == constants.NO_DNS_DOMAIN:
        # Browsers treat `a.localhost` and `b.localhost` as different sites, so a
        # login cookie would not reach the project's other service.
        return f"{web.subdomain}.{project_id}.{domain}"
    if web.subdomain:
        return f"{web.subdomain}--{project_id}.{domain}"
    return f"{project_id}.{domain}"


def build_overlay(project_id: str, webs: list[WebSpec], domain: str, *,
                  services: Sequence[str] = (),
                  secret_names: Iterable[str] = (),
                  declared: Mapping[str, set[str]] | None = None,
                  file_secrets: Mapping[str, str] | None = None,
                  also_on: str | None = None) -> dict:
    overlay_services: dict = {}
    for web in webs:
        router = f"{project_id}--{web.service}"
        rule = " || ".join(f"Host(`{host_for(project_id, web, d)}`)"
                           for d in (domain, also_on) if d)
        overlay_services[web.service] = {
            "networks": ["default", constants.EDGE_NETWORK],
            "labels": {
                "traefik.enable": "true",
                f"traefik.http.routers.{router}.rule": rule,
                f"traefik.http.services.{router}.loadbalancer.server.port":
                    str(web.port),
            },
        }
    names = sorted(secret_names)
    if names:
        declared = declared or {}
        # Bare names: compose takes each value from its own environment,
        # so no value is ever written into the project folder.
        for service in dict.fromkeys([*services, *overlay_services]):
            # A value the service sets itself is the project's explicit choice.
            own = [n for n in names if n not in declared.get(service, set())]
            if own:
                overlay_services.setdefault(service, {})["environment"] = own
    overlay: dict = {
        "services": overlay_services,
        "networks": {constants.EDGE_NETWORK: {"external": True}},
    }
    if file_secrets:
        mounted = sorted(file_secrets)
        for service in dict.fromkeys([*services, *overlay_services]):
            overlay_services.setdefault(service, {})["secrets"] = mounted
        overlay["secrets"] = {n: {"file": file_secrets[n]} for n in mounted}
    return overlay
