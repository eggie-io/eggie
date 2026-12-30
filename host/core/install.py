from __future__ import annotations

import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from host.core.constants import API_UNCONFIGURED
from host.core.provider import CheckResult

# Resolved from this module rather than from cli.py: cli.py is the frozen
# entry script, whose __file__ points at the bundle root instead of at
# host/, so an entry-script lookup misses the bundled template.
VERIFY_TEMPLATE = (Path(__file__).resolve().parent.parent
                    / "provision" / "nginx-hello")


class InstallState:
    """Which steps have finished, so a resume or re-run skips them."""

    def __init__(self, path):
        self._path = Path(path)

    def completed(self) -> set[str]:
        try:
            data = json.loads(self._path.read_text())
        except (OSError, json.JSONDecodeError):
            return set()
        steps = data.get("completed", [])
        return set(steps) if isinstance(steps, list) else set()

    def mark(self, step: str) -> None:
        done = self.completed()
        done.add(step)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps({"completed": sorted(done)}))

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)


def remove_vm_data(root: Path, install_dir: Path) -> None:
    """Everything that goes with the VM itself.

    install_dir is removed even though `destroy()` normally empties it: a
    failed or partial destroy strands a multi-gigabyte disk image there.
    """
    InstallState(root / "install-state.json").clear()
    shutil.rmtree(install_dir, ignore_errors=True)


def remove_downloads(root: Path) -> None:
    """The cached guest image and the managed Lima runtime.

    Separate from remove_vm_data because the desktop app offers this as its
    own choice -- it is disk space, not state, and a user may want to keep it
    to avoid re-downloading several hundred megabytes.
    """
    shutil.rmtree(root / "cache", ignore_errors=True)
    # macOS only in practice (root/lima is never created on Windows), but
    # harmless to remove unconditionally: setup's install_runtime step puts
    # the managed Lima here (lima_install.managed_root), and leaving it
    # behind was the ~100 MB --purge never actually cleaned up.
    shutil.rmtree(root / "lima", ignore_errors=True)


@dataclass(frozen=True)
class Progress:
    step: str
    status: str          # running | done | skipped | failed | reboot
    message: str = ""
    # How far through a long step we are, 0.0-1.0, and only for a step that
    # declared `progress=True`. None on every other event, including the
    # `running` one that opens such a step.
    fraction: float | None = None


@dataclass(frozen=True)
class Step:
    name: str
    run: Callable[..., str | None]
    # Run on every invocation, never recorded as done. For the steps that prove
    # or report the outcome, and those whose product can go away without setup
    # hearing about it: the VM, or a Windows feature.
    always_run: bool = False
    # Plain-language next move for the user when this step fails.
    action: str = ""
    # Set by a provider that names its own step -- "Installing Lima" is Lima's
    # word, not the installer's. Empty means the UI picks the text.
    label: str = ""
    # When true, `run` is called with an `emit(done, total)` callable instead
    # of with nothing. Only the two download steps set it; every other step,
    # and every toy step in the tests, keeps the no-argument signature.
    progress: bool = False
    # When true, `run` is called with a `say(message)` callable that replaces
    # the row's "Working…" with the message. Exclusive with `progress`.
    says: bool = False


# Shown when RunOnce relaunches setup at logon: a window that opens by itself
# after a restart has to say why it is there.
RESUME_NOTICE = "Continuing setup after the restart — you don't need to do anything."


class RebootRequired(Exception):
    """The machine must restart before the remaining steps can run."""


class InstallError(RuntimeError):
    def __init__(self, step: str, message: str, action: str = ""):
        super().__init__(f"{step}: {message}")
        self.step = step
        self.message = message
        self.action = action


SETUP_LOCK = "setup.lock"
_LOCK_BEAT = 5.0
_LOCK_STALE = 30.0


class SetupRunning(RuntimeError):
    def __init__(self):
        super().__init__("Setup is already running on this computer. "
                         "Wait for it to finish.")


def setup_running(root: Path, *, clock=time.time) -> bool:
    try:
        return clock() - (Path(root) / SETUP_LOCK).stat().st_mtime < _LOCK_STALE
    except OSError:
        return False


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # A scanner holding the file open: it goes stale by itself.
        pass


@contextmanager
def setup_lock(root: Path, *, clock=time.time):
    """One setup at a time, the window's or `eggie setup --headless`. The file
    is re-stamped while its setup runs, so one a killed process left stops counting."""
    path = Path(root) / SETUP_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if setup_running(root, clock=clock):
                raise SetupRunning() from None
            _remove(path)
    else:
        raise SetupRunning()
    stop = threading.Event()

    def beat():
        while not stop.wait(_LOCK_BEAT):
            try:
                os.utime(path)
            except OSError:
                pass

    threading.Thread(target=beat, daemon=True, name="eggie-setup-lock").start()
    try:
        yield
    finally:
        stop.set()
        _remove(path)


def run_install(steps: list[Step], state: InstallState,
                report: Callable[[Progress], None]) -> None:
    done = state.completed()
    for step in steps:
        if step.name in done and not step.always_run:
            report(Progress(step.name, "skipped"))
            continue
        report(Progress(step.name, "running"))
        try:
            if step.progress:
                message = step.run(_emitter(step.name, report))
            elif step.says:
                message = step.run(lambda text: report(Progress(step.name, "running", text)))
            else:
                message = step.run()
        except RebootRequired:
            # The reboot itself satisfies the gate; resuming must step past it.
            state.mark(step.name)
            report(Progress(step.name, "reboot"))
            raise
        except DeadEnd:
            # No message: its text is technical, and both front doors follow
            # with the plain words of dead_end_copy.
            report(Progress(step.name, "failed"))
            raise
        except Exception as e:
            report(Progress(step.name, "failed", str(e)))
            action = _CODE_ACTIONS.get(getattr(e, "code", None), step.action)
            raise InstallError(step.name, str(e), action) from e
        # An always-run step is never persisted: recording it would claim a
        # proof that is only valid for the run that produced it.
        if not step.always_run:
            state.mark(step.name)
        report(Progress(step.name, "done", message or ""))


def _emitter(name: str, report: Callable[[Progress], None]):
    """A fraction channel for one step, throttled to whole percents.

    `fetch` calls back once per megabyte, which is 391 events for the rootfs.
    The UI drains a queue on a timer and would cope, but a headless run would
    not, and neither would a log file.
    """
    last = [-1]

    def emit(done: int, total: int) -> None:
        if not total:
            return          # no Content-Length: nothing truthful to report
        percent = int(done * 100 / total)
        if percent == last[0]:
            return
        last[0] = percent
        report(Progress(name, "running", fraction=done / total))

    return emit


class DeadEnd(RuntimeError):
    """A blocking check no code can fix — the user must act.

    The message is the checks' technical text, for the log; what the user
    reads comes from `dead_end_copy` of each check.
    """

    def __init__(self, message: str, checks: Sequence[CheckResult] = ()):
        super().__init__(message)
        self.checks = tuple(checks)
        self.code = next((c.code for c in self.checks if c.code), None)


@dataclass(frozen=True)
class DeadEndCopy:
    title: str
    text: str
    help_url: str = ""


VIRTUALIZATION_HELP_URL = "https://eggie.io/docs/enable-virtualization"

_DEAD_ENDS = {
    "cpu_virtualization_off": DeadEndCopy(
        "Your computer has virtualization turned off",
        "Eggie needs it to run its Linux kitchen. It's a one-time switch in your "
        "computer's startup settings, and takes about 5 minutes.",
        VIRTUALIZATION_HELP_URL),
    "windows_build_too_old": DeadEndCopy(
        "Windows needs an update first",
        "Eggie needs Windows 10 22H2 or newer. Open Settings → Windows Update, "
        "install what it offers, restart, then press Check again."),
    "low_disk_space": DeadEndCopy(
        "Not enough free disk space",
        "Eggie needs at least 10 GB free. Delete or move some files, then press "
        "Check again."),
    "macos_too_old": DeadEndCopy(
        "This Mac's macOS is too old",
        "Eggie needs macOS 13 or newer. Open System Settings → General → "
        "Software Update."),
}


def dead_end_copy(check: CheckResult) -> DeadEndCopy:
    known = _DEAD_ENDS.get(check.code or "")
    if known is not None:
        return known
    return DeadEndCopy("This computer needs a change before setup can continue",
                       check.fix or check.label)


def help_url(code: object) -> str:
    known = _DEAD_ENDS.get(code) if isinstance(code, str) else None
    return known.help_url if known is not None else ""


def preflight_step(provider) -> None:
    diagnosis = provider.preflight()
    dead = diagnosis.dead_ends
    if dead:
        raise DeadEnd("\n".join(
            f"{c.label}: {c.fix}" if c.fix else c.label for c in dead), dead)


def remediate_step(provider, say: Callable[[str], None]) -> None:
    for check in provider.preflight().fixable:
        provider.apply_remedy(check.remedy, say)


def reboot_gate_step(provider) -> None:
    if provider.reboot_required():
        raise RebootRequired()


class ApiNotAccepted(RuntimeError):
    """The API is serving, but refuses every authenticated call and a
    re-provision did not change that."""

    code = "api_not_accepted"


# The API answers one of these when it has no usable token of its own, or
# when the one this host is holding is not the one it started with. Neither
# clears with time: the token is read once, at container startup.
_TOKEN_CODES = frozenset({API_UNCONFIGURED, "unauthorized"})


class ApiIncompatible(RuntimeError):
    """The API serves an API number this host does not speak."""

    code = "api_incompatible"


# `docker compose up -d` returns before the API container is serving, so the
# first call after an install or a repair legitimately answers "connection
# refused".
API_RESTART_TIMEOUT = 30.0


def _once_serving(call, sleep, timeout: float):
    from host.client import ApiUnavailableError
    deadline = time.monotonic() + timeout
    while True:
        try:
            return call()
        except ApiUnavailableError:
            if time.monotonic() >= deadline:
                raise
        sleep(1.0)


def _incompatible(api) -> str:
    from host.core import constants

    supported = ", ".join(str(n) for n in sorted(constants.SUPPORTED_API))
    return ("This app and the Eggie service inside the virtual machine are "
            "versions that cannot work together.\n"
            f"service API {api}, app supports {supported}")


def connect_step(provider, *, client=None, reconnect=None, update=None,
                 sleep=time.sleep):
    """Check the API speaks a version this host supports and accepts this
    host's token.

    `update` moves the runtime to a release speaking a supported API and
    returns a client for it. `reconnect` reinstalls the runtime in repair mode
    -- recreating the API so it re-reads its token -- and returns a client
    holding the token the VM has now. Returning None keeps the current client.
    """
    from host.client import ApiClient, ApiError
    from host.core import constants
    from host.core.bootstrap import BootstrapError

    client = client or ApiClient.for_provider(provider)
    # 0.1.0 APIs predate the field and serve api 1.
    api = _once_serving(client.health, sleep, API_RESTART_TIMEOUT).get("api", 1)
    updated = False
    if api not in constants.SUPPORTED_API:
        if update is None:
            raise ApiIncompatible(_incompatible(api))
        try:
            client = update() or client
        except BootstrapError as e:
            raise ApiIncompatible(
                f"{_incompatible(api)}\nUpdating it did not work:\n{e}") from e
        api = _once_serving(client.health, sleep, API_RESTART_TIMEOUT).get("api", 1)
        if api not in constants.SUPPORTED_API:
            raise ApiIncompatible(_incompatible(api))
        updated = True
    # /health skips the token check; /version is the cheapest route that does not.
    try:
        client.version()
    except ApiError as e:
        if e.api_code not in _TOKEN_CODES or reconnect is None:
            raise
        client = reconnect() or client
        try:
            _once_serving(client.version, sleep, API_RESTART_TIMEOUT)
        except ApiError as again:
            if again.api_code not in _TOKEN_CODES:
                raise
            raise ApiNotAccepted(
                "The Eggie service that answered did not accept this computer, "
                "and setting the virtual machine up again did not change "
                "that. If Eggie is also running in another account on this "
                "computer, sign out of that account or restart the computer. "
                "If not, send us the report.\n"
                f"HTTP {again.status} {again.api_code}") from again
        return ("The Eggie service in the virtual machine was not accepting "
                "this computer, and has been reconnected.")
    if updated:
        return "The Eggie service in the virtual machine was updated."
    return None


class VerificationFailed(RuntimeError):
    """The smoke-test project did not serve a successful response."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def _default_http_get(url: str) -> int:
    from urllib.request import ProxyHandler, build_opener

    from .local_name import loopback_request
    # No system proxy: it could not reach a project on this computer.
    with build_opener(ProxyHandler({})).open(loopback_request(url), timeout=30) as response:
        return response.status


# Traefik publishes a router a beat after the container starts, so the first
# request after `compose up` answers 404 on a stack that is perfectly healthy.
READY_TIMEOUT = 30.0


def _await_http_ok(url: str, http_get, timeout: float, sleep) -> None:
    deadline = time.monotonic() + timeout
    while True:
        error = None
        code = None
        try:
            code = http_get(url)
        except Exception as e:
            error = e
        if code == 200:
            return
        if time.monotonic() >= deadline:
            # First line for the user, second for whoever they send it to.
            if error is not None:
                raise VerificationFailed(
                    f"The test project did not answer at {url}.\n"
                    f"{type(error).__name__}: {error}",
                    "verify_no_answer") from error
            raise VerificationFailed(
                f"The test project answered with an error at {url}.\n"
                f"The address returned HTTP {code} instead of 200.",
                "verify_http_error")
        sleep(0.5)


def verify_step(provider, template_dir: Path, domain: str, *, client=None,
                http_get=_default_http_get, ready_timeout: float = READY_TIMEOUT,
                sleep=time.sleep) -> None:
    """Run the bundled template through the API and require HTTP 200.

    The gate is the response the user's browser would get, not the job's own
    verdict: a container can run happily while its URL answers a proxy error.
    """
    from host.client import ApiClient, JobFailedError
    from host.core.constants import VERIFY_PROJECT_ID

    client = client or ApiClient.for_provider(provider)
    try:
        client.ensure_project(VERIFY_PROJECT_ID, domain=domain)
        client.upload_directory(VERIFY_PROJECT_ID, template_dir)
        try:
            result = client.wait_for_job(
                client.project_up(VERIFY_PROJECT_ID)).get("result") or {}
        except JobFailedError as e:
            status = e.result.get("status", "failed")
            raise VerificationFailed(
                "The test project's containers did not stay running.\n"
                f"status: {status}" + (f"\n{e}" if str(e) else ""),
                "verify_not_running") from e
        problem = result.get("problem")
        if problem:
            # The containers started, but the API already probed the URL
            # through Traefik and knows why it will not answer. Waiting out
            # the readiness window to report "did not respond" would replace
            # that explanation with a symptom.
            raise VerificationFailed(problem["message"], "verify_not_running")
        urls = result.get("urls") or []
        if not urls:
            raise VerificationFailed(
                "the smoke-test project exposed no HTTP address",
                "verify_no_address")
        _await_http_ok(urls[0], http_get, ready_timeout, sleep)
    finally:
        _teardown(client)


def _teardown(client) -> None:
    """Remove the smoke-test project, containers and state row alike, so a
    failed verify leaves nothing running and `eggie status` stays clean."""
    import sys

    from host.core.constants import VERIFY_PROJECT_ID
    # Read before the call: inside the `except` below, the exception being
    # handled is this one, not the one that is propagating.
    already_failing = sys.exc_info()[0] is not None
    try:
        client.delete_project(VERIFY_PROJECT_ID)
    except Exception as e:
        # Swallowed only while a failure is already on its way out -- masking
        # the reason verification failed is worse than a leaked container. On
        # the success path the leak is the only thing left to report.
        if not already_failing:
            raise VerificationFailed(
                "The test project worked, but it could not be removed from "
                "the virtual machine afterwards. Its containers may still be "
                f"running.\n{e}", "verify_cleanup_failed") from e


def finish_step(location, terminal: str) -> str:
    """The only step whose product is words. Every run must reach it.

    Both values come from the provider: the VM does not live in the same place
    on both platforms (Lima owns its own directory), and neither does the
    terminal the user is being sent to.
    """
    return (
        "Setup finished successfully.\n"
        f"The virtual machine and its files are in: {location}\n\n"
        f"To start a project, open {terminal} and run:\n\n"
        "    eggie up <folder>\n\n"
        "where <folder> is the folder that holds your docker-compose.yml.")


_ACTIONS = {
    "preflight": "This computer could not be checked. Restart it and run setup again.",
    "remediate": "Windows couldn't turn on what Eggie needs. Install any waiting "
                 "Windows updates, restart the computer and try again. If it fails "
                 "the same way, send us the report.",
    "reboot_gate": "Restart the computer and run setup again.",
    "fetch_image": "The Linux image could not be downloaded — the internet "
                   "connection was unavailable. Run setup again and the download "
                   "continues from where it stopped.",
    # A checksum mismatch unlinks the partial file (download.fetch), and an
    # unsupported processor never starts a download at all (archive_for) --
    # so "continues from where it stopped" was only ever true for one of the
    # three causes this step can fail with.
    "install_runtime": "Lima could not be downloaded. A dropped internet "
                       "connection resumes on the next run; a checksum "
                       "mismatch starts the download over; an unsupported "
                       "processor cannot run Lima at all. Run setup again.",
    "create_vm": "The virtual machine could not be created or started. Make sure "
                 "there is at least 10 GB free and try again. If it fails the same "
                 "way, send us the report.",
    # Neither sentence below may say where the detail is: the headless CLI
    # prints this action after the detail, the wizard shows this action AS
    # the detail label with the raw error in the log box beneath it -- "above"
    # is true in one front door and false in the other.
    "bootstrap": "Eggie could not be installed inside the virtual machine. "
                 "The error came from inside it; open the log for the exact "
                 "text. Run setup again; if it fails the same way twice, "
                 "send us the log.",
    "connect": "The Eggie service inside the virtual machine would not work "
               "with this app, or would not accept this computer. Open the "
               "log to see which. Run setup again; if it fails the same way "
               "twice, send us the log.",
    "verify": "The test project did not answer. Run setup again; if it fails a "
              "second time, send us the log.",
}

# Wins over the step's action: one step can fail for causes that need
# different moves, and `elevation_declined` comes from more than one step.
_CODE_ACTIONS = {
    "wsl_update_failed": "Windows couldn't update its Linux support just now. This "
                         "usually fixes itself: wait a minute and try again. If it "
                         "keeps failing, restart your computer and try once more.",
    "wsl_features_still_off": "Virtual Machine Platform is still off. Open \"Turn Windows "
                              "features on or off\" from the Start menu, tick it and "
                              "restart. If that doesn't help, send us the report.",
    "bootstrap_no_network": "Eggie's virtual machine couldn't reach the sites it installs "
                            "from. A VPN, an antivirus or a company network often blocks "
                            "them: pause it and try again. The log says what was blocked. "
                            "If it keeps failing, send us the report.",
    # A repair gives the VM's own API the right token, so a second refusal
    # comes from another account's Eggie holding the port.
    "api_not_accepted": "Eggie is probably already running in another account on this "
                        "computer, and only one account can use it at a time. Sign out of "
                        "that account, or restart the computer, then try again. If no other "
                        "account uses Eggie, send us the report.",
    "elevation_declined": "Windows asked for permission and it wasn't given. Try "
                          "again and choose Yes when Windows asks.",
}


def default_steps(provider, *, cache_dir, template_dir: Path, domain,
                  exe_path: str, reopen_after_dead_end: bool = True) -> list[Step]:
    from .download import fetch
    from .runtime_update import follow_app

    # None when the VM platform fetches its own guest image -- Lima names it in
    # eggie.yaml and limactl caches it. There is then no rootfs for the host to
    # download and no download step to run, rather than a step that quietly does
    # nothing.
    image = provider.image()
    rootfs = None
    if image is not None:
        # Assigned here rather than inside fetch_image: that step is skipped on
        # a resume or a re-run, and create_vm needs the path in every process.
        rootfs = Path(cache_dir) / image.url.rsplit("/", 1)[-1]
        provider.rootfs = rootfs

    def fetch_image(emit):
        fetch(image, rootfs, on_progress=emit)

    def gate():
        if provider.reboot_required():
            provider.register_resume(exe_path)
        reboot_gate_step(provider)

    def step(name: str, run, *, always_run: bool = False, label: str = "",
             progress: bool = False, says: bool = False) -> Step:
        return Step(name, run, always_run=always_run, action=_ACTIONS.get(name, ""),
                    label=label, progress=progress, says=says)

    def preflight():
        try:
            preflight_step(provider)
        except DeadEnd as e:
            # The fix is a trip into the firmware settings, so the user comes
            # back through a restart. Once only: a reopened launch that still
            # dead-ends would otherwise reopen setup at every sign-in.
            if reopen_after_dead_end and any(
                    c.code == "cpu_virtualization_off" for c in e.checks):
                provider.register_resume(exe_path)
            raise

    steps = [step("preflight", preflight)]
    # What the VM platform itself needs, which on macOS is Lima. None on
    # Windows, where wsl.exe is part of the OS -- the same shape as image():
    # the step is absent rather than present and skipped.
    runtime = provider.runtime()
    if runtime is not None:
        steps.append(step("install_runtime", runtime.run, always_run=True,
                          label=runtime.label, progress=True))
    # Only where the host OS has features setup can turn on. macOS ships its
    # virtualization framework, so there is nothing to enable and no restart to
    # wait for, and a step list that showed both would be describing Windows.
    if provider.remediable:
        steps += [
            step("remediate", lambda say: remediate_step(provider, say), says=True,
                 always_run=True),
            step("reboot_gate", gate, always_run=True),
        ]
    # Only preflight may be remembered across runs: Windows features can go off
    # again, or never come on after the restart. Everything below is a fact
    # about the VM, and each re-derives it cheaply -- fetch() returns on a
    # matching digest, create() on an existing distro, bootstrap() on a matching
    # guest marker -- so re-running them costs seconds and skipping them costs a
    # WSL_E_DISTRO_NOT_FOUND minutes later.
    if image is not None:
        steps.append(step("fetch_image", fetch_image, always_run=True, progress=True))
    # On disk, not in memory: a setup that fails between creating the VM and
    # restarting it must still restart on the re-run, which finds the VM
    # existing. Only creating the VM sets it, so a VM in use is never restarted.
    restart_owed = Path(cache_dir) / RESTART_OWED

    def create_vm():
        if _ensure_vm_running(provider) and provider.restart_after_first_bootstrap:
            restart_owed.parent.mkdir(parents=True, exist_ok=True)
            restart_owed.touch()

    steps.append(step("create_vm", create_vm, always_run=True))
    # Only where the VM is reached over SSH. Placed after create_vm because it
    # reads the connection details the VM platform writes when it starts.
    shortcut = provider.ssh_shortcut()
    if shortcut is not None:
        steps.append(step("ssh_alias", shortcut, always_run=True))

    def first_bootstrap():
        _bootstrap(provider)
        follow_app(provider)
        if restart_owed.exists():
            restart_new_vm(provider)
            restart_owed.unlink()

    steps += [
        step("bootstrap", first_bootstrap, always_run=True),
        # Before verify: a mismatched or refusing API is one sentence here,
        # not a 404 or 401 minutes into the smoke test.
        step("connect", lambda: connect_with_updates(provider), always_run=True),
        step("verify", lambda: verify_step(provider, template_dir, domain),
             always_run=True),
        step("finish", lambda: finish_step(provider.location, provider.terminal),
             always_run=True),
    ]
    return steps


def _ensure_vm_running(provider) -> bool:
    """Existing is not running. `eggie setup`'s summary told a user with a
    stopped VM to "run setup again to start it", but nothing in this list ever
    called `start()` -- Lima's `shell` refuses a stopped instance outright
    ("... is stopped, run 'limactl start ...'"), which is why only a Lima run
    ever surfaced this: `wsl.exe -d` auto-starts a distro, so WSL2 hid the gap
    behind its own exec() calls. True when the VM was created here."""
    if provider.exists():
        provider.start()
        return False
    provider.create()
    return True


# A cold boot brings Docker and the whole stack up before the API answers;
# the connect step's own wait is sized for one container restarting.
BOOT_TIMEOUT = 120.0
RESTART_OWED = "vm-restart-owed"


def restart_new_vm(provider, *, client=None, sleep=time.sleep) -> None:
    """Boot settings the runtime writes (on WSL, /etc/wsl.conf) apply only
    from the VM's next start. A VM this run created has no session to
    interrupt yet, so it gets that start now, not at a reboot weeks away."""
    from host.client import ApiClient

    provider.stop()
    provider.start()
    client = client or ApiClient.for_provider(provider)
    _once_serving(client.health, sleep, BOOT_TIMEOUT)


def _bootstrap(provider, *, repair: bool = False) -> None:
    from .bootstrap import bootstrap
    bootstrap(provider, repair=repair)


def reconnect_runtime(provider):
    """Reinstall in repair mode, which recreates the API container so it
    re-reads its token, then dial it with the token the VM holds now (the
    client caches the one it was built with)."""
    from host.client import ApiClient

    _bootstrap(provider, repair=True)
    return ApiClient.for_provider(provider)


def update_runtime(provider):
    """Move the VM to the newest release speaking an API this host supports, or
    a VM on dev to dev's newest build: only follow_app takes one off it."""
    from host.client import ApiClient
    from . import constants
    from .bootstrap import bootstrap
    from .runtime_update import installed_ref

    on_dev = installed_ref(provider) == constants.DEV_BRANCH
    bootstrap(provider, update=True, ref=constants.DEV_BRANCH if on_dev else "")
    return ApiClient.for_provider(provider)


def connect_with_updates(provider):
    from .runtime_update import declare_supported

    declare_supported(provider)
    return connect_step(provider, reconnect=lambda: reconnect_runtime(provider),
                        update=lambda: update_runtime(provider))
