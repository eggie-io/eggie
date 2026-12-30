"""Is this machine set up? Asked cheaply, and answered without raising.

The setup window calls `probe()` before it draws its first screen, to decide
whether to open on a status screen or run install. `host.client` is imported
lazily inside `probe()`, matching `host/core/install.py`: importing it at
module level would drag the HTTP client into every import of this module.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import constants
from .provider import VmUnresponsive
from .runtime_update import branch_by_app


@dataclass(frozen=True)
class Readiness:
    """What the window knows before it draws anything.

    Every field is a fact it managed to establish; `problem` holds the first
    one it could not, in the words whoever refused gave. Nothing here raises --
    a probe that threw would leave the window with nothing to show at all.
    """
    vm_exists: bool = False
    vm_reachable: bool = False
    runtime_version: str | None = None
    api_version: int | None = None
    # The branch an app, not a person, put the VM on.
    runtime_by_app: str = ""
    problem: str = ""
    # `problem` came from the platform under the VM, not from anything in it.
    unresponsive: bool = False

    @property
    def ready(self) -> bool:
        return (self.vm_exists and self.vm_reachable
                and bool(self.runtime_version)
                and self.api_version in constants.SUPPORTED_API)


def _default_client_factory(provider):
    from host.client import ApiClient
    return ApiClient.for_provider(provider)


def probe(provider, *, client_factory=None) -> Readiness:
    """Ask the three questions that decide which screen opens.

    `vm_reachable` is `exec(["true"]).ok` rather than a new provider member for
    "is it running": reaching the guest is the fact that matters, both
    platforms answer it identically, and the Protocol already offers `exec`.

    Each stage has its own `try`, rather than one wrapping the whole function:
    a provider that throws (a hung `wsl.exe`, say) must come back as a fact
    in `problem`, not as a crash in the caller that hasn't drawn anything yet
    -- but it must also keep every fact already established. A single
    catch-all around the whole body would reset a `vm_exists=True` learned two
    lines earlier back to unknown, which is a wart in exactly the module whose
    entire job is reporting what it managed to establish.
    """
    client_factory = client_factory or _default_client_factory

    try:
        exists = provider.exists()
    except Exception as e:
        return Readiness(problem=f"{e}",
                         unresponsive=isinstance(e, VmUnresponsive))
    if not exists:
        return Readiness()

    try:
        # exec() boots a stopped WSL distro, which would undo Stop.
        if not provider.running():
            return Readiness(vm_exists=True)
    except Exception as e:
        return Readiness(vm_exists=True, problem=f"{e}",
                         unresponsive=isinstance(e, VmUnresponsive))

    try:
        reachable = provider.exec(["true"]).ok
    except Exception as e:
        return Readiness(vm_exists=True, problem=f"{e}",
                         unresponsive=isinstance(e, VmUnresponsive))
    if not reachable:
        return Readiness(vm_exists=True)

    try:
        marker = provider.exec(["cat", constants.RUNTIME_MARKER])
        runtime = marker.stdout.strip() if marker.ok else ""
        by_app = branch_by_app(provider, runtime)
    except Exception as e:
        return Readiness(vm_exists=True, vm_reachable=True, problem=f"{e}",
                         unresponsive=isinstance(e, VmUnresponsive))
    if not runtime:
        return Readiness(vm_exists=True, vm_reachable=True)

    # Constructing the client and asking it for /health are one stage: both
    # can throw (a refused connection, a client_factory that never dials
    # anything), and `.health()` is not guaranteed to hand back a dict --
    # `.get` on a `None` or a list raises too, and belongs here rather than
    # crashing the caller.
    try:
        client = client_factory(provider)
        api = client.health().get("api", 1)
        # /health takes no token: another account's Eggie on this port passes it.
        if api in constants.SUPPORTED_API:
            client.version()
    except Exception as e:
        return Readiness(vm_exists=True, vm_reachable=True,
                          runtime_version=runtime, problem=f"{e}",
                          unresponsive=isinstance(e, VmUnresponsive))
    return Readiness(vm_exists=True, vm_reachable=True,
                      runtime_version=runtime, api_version=api, runtime_by_app=by_app)
