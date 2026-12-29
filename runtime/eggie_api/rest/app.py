from __future__ import annotations

from fastapi import FastAPI

from ..config import ApiConfig
from ..wiring import Services, build
from . import auth, errors
from .routers import (account, addresses, desktop_events, files, github, github_publish, instance_key_sync, instance_keys, instances, jobs,
                      lifecycle, local_address, projects, public, push, recipes, runtime_update, secrets,
                      sessions, system, transfers, uploads)

FEATURES = (system, account, github, projects, lifecycle, files, uploads,
            secrets, jobs, public, recipes, desktop_events)


def create_app(*, config: ApiConfig | None = None, services: Services | None = None,
               **overrides) -> FastAPI:
    """A factory on purpose: no module-level app, so importing this opens no
    sqlite file and starts no thread."""
    if services is not None:
        if overrides:
            raise TypeError("services and overrides are mutually exclusive")
        config = config or services.config
    else:
        config = config or ApiConfig.from_env()
        services = build(config, **overrides)
    app = FastAPI(title="eggie-api", version=config.version)
    app.state.services = services
    errors.install(app)
    # Read once at startup, not per request. The API binds 0.0.0.0 inside
    # the VM (WSL2's localhostForwarding needs that), so every container in
    # the VM can otherwise reach an API holding the Docker socket. A missing
    # or empty token file must close every authenticated route, never open
    # one -- Phase 3 replaces this shared, VM-wide token with a service-issued
    # device token per host.
    auth.install(app, token=auth.read_token(config.token_path),
                 sessions=services.sessions, config=config)
    for feature in FEATURES:
        router = feature.build(services)
        app.include_router(router)
        app.include_router(router, prefix="/api")
    app.include_router(public.build_console(services), prefix="/api")
    app.include_router(instances.build_console(services), prefix="/api")
    app.include_router(runtime_update.build_console(services), prefix="/api")
    app.include_router(push.build_console(services), prefix="/api")
    app.include_router(github_publish.build_console(services), prefix="/api")
    app.include_router(sessions.build(services))
    if not config.site_host:
        app.include_router(instance_keys.build(services))
        router = local_address.build(services)
        app.include_router(router)
        app.include_router(router, prefix="/api")
    if config.site_host:
        app.include_router(transfers.build(services))
        app.include_router(instance_key_sync.build(services))
        router = addresses.build(services)
        app.include_router(router)
        app.include_router(router, prefix="/api")
        app.include_router(addresses.build_console(services), prefix="/api")
        app.include_router(addresses.build_challenge(services))
    return app
