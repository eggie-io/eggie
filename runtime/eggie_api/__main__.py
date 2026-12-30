from __future__ import annotations

import os

import uvicorn

from .config import ApiConfig
from .infra.migrate import SchemaTooNew
from .rest.app import create_app
from .wiring import build

# Login accounts are never this process's uid: they reach what it creates in a
# project through the docker group, so its own folders and files must come out
# group-writable. install.sh's default ACL on the projects folder does the same
# for everyone, but a machine that lost it left every project made in the
# console 2755 and closed to the coding agent.
UMASK = 0o002


def main() -> None:
    os.umask(UMASK)
    config = ApiConfig.from_env()
    try:
        services = build(config)
    except SchemaTooNew as e:
        # `restart: always` loops this container, so the log is all anyone has
        # to go on: one line that says what to do, not a traceback.
        raise SystemExit(f"eggie-api will not start: {e}") from None
    app = create_app(config=config, services=services)
    services.account.seed_from(config.account_seed)
    services.account.resume()
    services.sync.start()
    if services.local_address:
        services.local_address.start()
    services.lifecycle.resume_all()
    # Defaults to 0.0.0.0 because the host reaches the API through the VM's
    # port mapping; narrowing the bind address is a later task's decision.
    uvicorn.run(app, host=config.bind_host, port=config.port)


if __name__ == "__main__":
    main()
