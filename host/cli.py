import sys
import time
from contextlib import contextmanager
from enum import Enum

import typer

from host.core.diagnose import render_diagnosis
from host.providers import get_desktop, get_provider

app = typer.Typer(help="Eggie: VM + Docker + one exposed port.", no_args_is_help=True)

_provider_factory = get_provider  # tests override this
_desktop_factory = get_desktop


def _desktop():
    return _desktop_factory()


def _provider():
    return _provider_factory()


def _default_client():
    from host.client import ApiClient
    return ApiClient.for_provider(_provider())


_client_factory = _default_client  # tests override this


def _default_cloud():
    """(CloudAccount, CloudClient) on the file the desktop app signs in to."""
    from host.core.cloud.client import default_cloud
    from host.providers import account_path
    return default_cloud(account_path())


_cloud_factory = _default_cloud  # tests override this


def _default_open_url(url: str) -> None:
    import webbrowser

    from host.desktop.shell import web_links_only
    web_links_only(webbrowser.open)(url)


_open_url = _default_open_url  # tests override this
_sleep = time.sleep  # tests override this


def _default_events():
    import os

    from host.desktop.telemetry import make_sender
    return make_sender(_desktop(), frozen=getattr(sys, "frozen", False), env=os.environ)


_events_factory = _default_events  # tests override this


def _client():
    return _client_factory()


def _default_connector(say):
    import os
    from pathlib import Path

    from host.core.connect.flow import Connector
    provider = _provider()
    return Connector(lambda: _cloud_factory()[1], provider, home=Path.home(), env=os.environ,
                     computer_name=provider.computer_name(), say=say)


_connector_factory = _default_connector  # tests override this


@contextmanager
def _api_errors():
    """Every failure the API can report is already a sentence written for a
    user; printing a traceback or a status code over it loses the only text
    that says what went wrong."""
    from host.client import (ApiError, ApiUnavailableError, JobFailedError,
                             JobTimeoutError)
    from host.core.cloud.account import NotSignedIn
    try:
        yield
    except (ApiError, ApiUnavailableError, JobFailedError,
            JobTimeoutError, NotSignedIn) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1)


@contextmanager
def _vm_errors():
    """The providers raise a plain RuntimeError carrying `wsl.exe`'s own words
    when a VM operation fails. A traceback would bury the one line that says
    what happened."""
    try:
        yield
    except (RuntimeError, OSError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1)


@app.callback()
def callback():
    """Eggie CLI."""
    # Captured output on Windows is in the ANSI code page, which has no tick or
    # middle dot: `eggie connect` run by a coding agent died on its first line.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


@app.command()
def version():
    """Print the Eggie version."""
    from host.core import constants

    typer.echo(f"eggie {constants.APP_FULL_VERSION}")


@app.command()
def doctor():
    """Report whether this host can run the VM, and how to fix what's missing."""
    provider = get_provider()
    diag = provider.is_supported()
    typer.echo(render_diagnosis(diag))
    raise typer.Exit(code=0 if diag.ok else 1)


vm = typer.Typer(help="Manage the Eggie VM.", no_args_is_help=True)
app.add_typer(vm, name="vm")


@vm.command("create")
def vm_create():
    """Create the VM and install Eggie inside it."""
    from host.core.bootstrap import bootstrap, BootstrapError
    with _vm_errors():
        p = _provider()
        if p.exists():
            typer.echo("VM already exists; checking the Eggie install.")
        else:
            typer.echo("Creating VM…")
            p.create()
        typer.echo("Installing Eggie in the VM (a few minutes)…")
        try:
            bootstrap(p)
        except BootstrapError as e:
            typer.echo(f"\nBootstrap failed.\n{e}")
            raise typer.Exit(code=1)
    typer.echo("VM ready.")


@vm.command("start")
def vm_start():
    with _vm_errors():
        _provider().start()
    typer.echo("VM started.")


@vm.command("stop")
def vm_stop():
    with _vm_errors():
        _provider().stop()
    typer.echo("VM stopped.")


@vm.command("destroy")
def vm_destroy():
    with _vm_errors():
        _provider().destroy()
    typer.echo("VM destroyed.")


port = typer.Typer(help="Reach a port inside the VM from this machine.",
                   no_args_is_help=True)
app.add_typer(port, name="port")


@port.command("add")
def port_add(guest_port: int, host_port: int):
    """Reach the VM's GUEST_PORT on this machine's HOST_PORT.

    For the ports the VM does not publish itself -- a database, a queue, a
    debugger -- so a tool on this machine can connect to one.
    """
    with _vm_errors():
        _provider().forward(guest_port, host_port)
    typer.echo(f"localhost:{host_port} now reaches port {guest_port} in the VM.")


@port.command("remove")
def port_remove(guest_port: int, host_port: int):
    """Stop reaching the VM's GUEST_PORT on HOST_PORT."""
    with _vm_errors():
        _provider().unforward(guest_port, host_port)
    typer.echo(f"localhost:{host_port} no longer reaches the VM.")


@port.command("list")
def port_list():
    """Show every port forward currently in place."""
    with _vm_errors():
        pairs = _provider().forwards()
    if not pairs:
        typer.echo("No port forwards.")
        return
    for guest_port, host_port in pairs:
        typer.echo(f"localhost:{host_port} -> {guest_port} in the VM")


from pathlib import Path as _Path


@app.command()
def up(directory: str = typer.Argument(".", help="Project directory with a docker-compose.yml")):
    """Bring a compose project up and print its URL(s)."""
    from host.client import JobFailedError, project_id_for
    from host.core.constants import COMPOSE_FILE

    local = _Path(directory).resolve()
    project_id = project_id_for(local.name)

    with _api_errors():
        client = _client()
        client.ensure_project(project_id)
        client.upload_directory(project_id, local)
        if not (local / COMPOSE_FILE).is_file():
            # A folder with no compose file is still a real import: the
            # upload above already happened, and the coding agent inside the
            # VM writes the compose file later. This is the outcome the
            # desktop app's Import screen exists for, not a refusal.
            typer.echo(f"{project_id} was imported. There is no "
                       f"{COMPOSE_FILE} yet, so there is nothing to start.")
            return
        typer.echo(f"Starting {project_id} in the VM…")
        try:
            job = client.wait_for_job(client.project_up(project_id))
        except JobFailedError as e:
            status = e.result.get("status", "failed")
            # First line for the user, second for whoever they send it to: a
            # bare `crash_looping` is not a sentence anyone can act on.
            typer.echo(f"{project_id} started, but its containers did not stay "
                       f"running. To see what they printed, run: "
                       f"eggie logs {project_id}", err=True)
            typer.echo(f"(status: {status})", err=True)
            if str(e):
                typer.echo(str(e), err=True)
            raise typer.Exit(code=1)
        result = job.get("result") or {}
        urls = result.get("urls") or []
        if not urls:
            # A successful run that printed nothing at all leaves the user
            # unsure whether anything happened.
            typer.echo(f"{project_id} started. No service is exposed over HTTP.")
        for url in urls:
            typer.echo(f"  {url}")
        problem = result.get("problem")
        if problem:
            # The containers did start, so this is not a failure -- but the
            # URL above will not answer until the user acts on this.
            typer.echo(problem["message"], err=True)


@app.command()
def down(project_id: str):
    """Stop a project's containers."""
    with _api_errors():
        client = _client()
        # Waited on, not fired and forgotten: `down` reporting success while
        # the containers are still stopping is a lie the next command trips on.
        client.wait_for_job(client.project_down(project_id))
    typer.echo(f"{project_id} stopped.")


@app.command()
def status():
    """List known projects and their status."""
    with _api_errors():
        projects = _client().list_projects()
    if not projects:
        typer.echo("No projects.")
        return
    for project in projects:
        urls = project.get("urls") or []
        typer.echo(f"{project['id']:<20} {project['status']:<16} "
                   f"{urls[0] if urls else ''}".rstrip())
        for url in urls[1:]:
            typer.echo(f"    {url}")
        problem = project.get("problem")
        if problem:
            typer.echo(f"    problem: {problem['message']}")


@app.command()
def logs(project_id: str, service: str = typer.Option(None)):
    """Show a project's container logs."""
    with _api_errors():
        text = _client().logs(project_id, service)
    typer.echo(text)


@app.command()
def destroy(project_id: str):
    """Stop and forget a project."""
    with _api_errors():
        result = _client().delete_project(project_id)
    typer.echo(f"{project_id} destroyed.")
    if not result.get("stopped", True):
        # The project row is gone either way, so a failed `compose down` here
        # leaves containers running that nothing will list again.
        typer.echo("Its containers may still be running in the VM: "
                   f"{result.get('detail', '').strip()}", err=True)
        raise typer.Exit(code=1)


@app.command()
def login():
    """Sign in to your Eggie account in the browser.

    The Eggie app and this command share one sign-in. It never asks for
    anything here: the page opens by itself and this waits until it is done."""
    from host.core.cloud.account import NotSignedIn

    account, cloud = _cloud_factory()
    with _api_errors():
        try:
            # Asked, not read from the file: a session ended from the web app still has one.
            user = cloud.me().get("user") or {}
        except NotSignedIn:
            sign_in = account.start()
        else:
            email = user.get("email")
            typer.echo(f"Already signed in as {email}." if email else "Already signed in.")
            return
    if not sign_in.url.lower().startswith(("https://", "http://")):
        typer.echo("Eggie answered with a sign-in link that is not a web address; "
                   "nothing was opened.", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Sign in to Eggie in the browser page that just opened. "
               f"It shows the code {sign_in.user_code}: {sign_in.url}")
    _open_url(sign_in.url)
    outcome = account.wait()
    if outcome == "signed_in":
        typer.echo(f"Signed in as {account.email}." if account.email else "Signed in.")
        return
    typer.echo("The sign-in was denied in the browser." if outcome == "denied" else
               "The sign-in page was not finished in time. Run eggie login again.", err=True)
    raise typer.Exit(code=1)


@app.command()
def kitchens():
    """List the kitchens on your Eggie account: name, status, owner, title.

    `eggie connect --kitchen NAME` takes a kitchen that is running and yours."""
    with _api_errors():
        rows = _cloud_factory()[1].instances()
    if not rows:
        typer.echo("No kitchens on this account.")
        return

    def cell(value) -> str:
        # A title is someone's free text: no escape codes or direction marks reach the terminal.
        return " ".join("".join(ch for ch in str(value or "")
                                if ch.isprintable() or ch.isspace()).split())

    table = [("NAME", "STATUS", "OWNER", "TITLE")] + [
        (cell(r.get("name")), cell(r.get("status")) or "unknown",
         "you" if r.get("is_owner") else "other", cell(r.get("display_name")))
        for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    for row in table:
        typer.echo("  ".join([*(row[i].ljust(widths[i]) for i in range(3)), row[3]]).rstrip())


class _Agent(str, Enum):
    claude = "claude"
    codex = "codex"
    cursor = "cursor"
    antigravity = "antigravity"


_AGENT_GUIDES = {_Agent.claude: "claude-code", _Agent.codex: "codex", _Agent.cursor: "cursor",
                 _Agent.antigravity: "antigravity"}
# Agents with no entry of their own: they need only the way in.
_ACCESS_ONLY = {_Agent.cursor, _Agent.antigravity}


def _default_guide(agent: _Agent, kind: str, ssh_host: str, kitchen: str) -> list[str]:
    """The app's own guide for this agent, as plain lines: what the person
    does in the agent's app once Eggie's side is connected."""
    import html
    import re

    from host.desktop.__main__ import ui_dir
    from host.desktop.agents import load, render_steps

    manifest = next(m for m in load(ui_dir()) if m.id == _AGENT_GUIDES[agent])
    steps = render_steps(manifest, _provider().guide_os, kind, ssh_host, kitchen)
    lines = []
    for step in steps:
        body = re.sub(r"</(li|p)>|<br>", " ", step["body"])
        body = " ".join(html.unescape(re.sub(r"<[^>]+>", "", body)).split())
        lines.append(f"{step['title']}: {body}")
    return lines


_guide_factory = _default_guide  # tests override this


@app.command()
def connect(agent: _Agent = typer.Argument(None, case_sensitive=False,
                                           help="Only this agent. cursor, antigravity: access only."),
            kitchen: list[str] = typer.Option(None, "--kitchen", metavar="NAME",
                                              help="Only this kitchen; repeatable."),
            local: bool = typer.Option(False, "--local", help="Only the VM on this computer."),
            remove: bool = typer.Option(False, "--remove", help="Undo instead.")):
    """Connect Claude Code and Codex to your kitchens and this computer's VM.

    With one agent and one place (--local, or a single --kitchen) it ends with
    the steps left in the agent's own app. It never asks a question: a sign-in
    or an approval opens in the browser."""
    if agent is None:
        agents = {"claude", "codex"}
    else:
        agents = set() if agent in _ACCESS_ONLY else {agent.value}
    kitchens = list(dict.fromkeys(kitchen or []))
    vm_named = local
    with _vm_errors():
        # Without a VM the Windows half has nothing to check and would report success.
        vm_missing = vm_named and not remove and not _provider().exists()
    if vm_missing:
        typer.echo("Eggie is not set up on this computer yet. "
                   "Open the Eggie app and let it finish setting up.", err=True)
        raise typer.Exit(code=1)
    with _api_errors(), _vm_errors():
        connector = _connector_factory(typer.echo)
        lines = (connector.remove if remove else connector.connect)(
            agents, kitchens if kitchens or vm_named else None, vm_named or not kitchens)
    for line in lines:
        if not line.target:
            typer.echo(line.text)
            continue
        mark = "\u2013" if line.neutral else "\u2713" if line.ok else "\u2717"
        where = f"{line.target} \u00b7 {line.agent}" if line.agent else line.target
        typer.echo(f"{mark} {where}: {line.text}")
    if not all(line.ok for line in lines):
        raise typer.Exit(code=1)
    if remove and not lines:
        # Access alone has nothing of its own: the way in stays for setup and the other agents.
        typer.echo("Nothing to undo.")
    if agent is None or remove or len(kitchens) + vm_named != 1:
        return
    from host.core.connect.flow import LOCAL

    reached = next((line for line in lines if line.alias), None)
    if reached is None and not vm_named:
        return
    steps = _guide_factory(agent, "local" if vm_named else "cloud",
                           reached.alias if reached else "",
                           LOCAL if vm_named else reached.target)
    typer.echo("\nConnected. What is left is done in the agent's app; "
               "give the person these steps:")
    for number, step in enumerate(steps, 1):
        typer.echo(f"{number}. {step}")


@app.command()
def setup(resume: bool = typer.Option(False, "--resume"),
          headless: bool = typer.Option(False, "--headless"),
          background: bool = typer.Option(False, "--background"),
          open_link: str = typer.Option("", "--open", hidden=True)):
    """Set up everything: check the host, create the VM, install Docker."""
    import sys as _sys
    from host.core import constants
    from host.core.install import (
        RESUME_NOTICE, VERIFY_TEMPLATE, DeadEnd, InstallError, InstallState, Progress,
        RebootRequired, dead_end_copy, default_steps, run_install,
    )
    from host.providers import default_install_dir

    root = default_install_dir().parent
    provider = _provider()
    state = InstallState(root / "install-state.json")

    def build_steps():
        return default_steps(
            provider,
            cache_dir=root / "cache",
            template_dir=VERIFY_TEMPLATE,
            domain=constants.DEFAULT_DOMAIN,
            exe_path=_sys.executable,
            reopen_after_dead_end=not resume,
        )

    if not headless:
        import os

        from host.desktop.__main__ import run
        from host.desktop.log import log_file
        from host.desktop.telemetry import start_sender

        # The installed app's own front door: its shortcut and Run value call `setup`.
        desktop = _desktop()
        events = start_sender(desktop, frozen=getattr(_sys, "frozen", False), env=os.environ)
        raise typer.Exit(code=run(provider, state, desktop=desktop,
                                  steps_factory=build_steps,
                                  resumed=resume, background=background,
                                  log_path=log_file(root), events=events,
                                  link=open_link))

    from host.core.events import error_code, failure_reason
    from host.core.install import SetupRunning, setup_lock
    from host.desktop.telemetry import report_local_name, who

    steps = build_steps()
    events = _events_factory()
    # A provider names its own step's words -- "Installing Lima 2.2.0" is
    # Lima's sentence, not the installer's (see Step.label) -- so headless
    # must use it too, the same way the window's step_label() does.
    labels = {s.name: s.label for s in steps if s.label}
    # One line per ten percent of a long step, not per whole-percent event:
    # `_emitter` already throttles to 391 events for the rootfs, which is 391
    # lines of terminal output otherwise -- headless printed nothing at all
    # between "[running] install_runtime" and the step's own "done".
    last_decile: dict[str, int] = {}

    def report(progress: Progress):
        if progress.status == "done" and progress.step == "connect":
            _sign_in_vm()
        label = labels.get(progress.step, progress.step)
        if progress.fraction is not None:
            decile = int(progress.fraction * 10)
            if last_decile.get(progress.step, -1) >= decile:
                return
            last_decile[progress.step] = decile
            typer.echo(f"[running] {label} — {decile * 10}%")
            return
        if progress.status not in ("running", "done", "failed"):
            return
        typer.echo(f"[{progress.status:>7}] {label}")
        if progress.message:
            typer.echo(progress.message)

    def failed(step: str, e: Exception) -> None:
        events.send("env_setup_step_failed", {"step": step, "error_code": error_code(e),
                                              "reason": failure_reason(e, **who()),
                                              **provider.take_setup_telemetry()})

    if resume:
        typer.echo(RESUME_NOTICE)
    started = time.monotonic()
    try:
        with setup_lock(root):
            events.send("env_setup_started")
            run_install(steps, state, report)
    except SetupRunning as e:
        typer.echo(str(e))
        raise typer.Exit(code=3)
    except RebootRequired:
        typer.echo("\nRestart your computer. Setup will continue on its own "
                   "when you log back in.")
        raise typer.Exit(code=2)
    except DeadEnd as e:
        failed("preflight", e)
        typer.echo("\nThis computer needs a change before setup can continue:")
        for check in e.checks:
            copy = dead_end_copy(check)
            typer.echo(f"\n{copy.title}\n{copy.text}")
            if copy.help_url:
                typer.echo(f"Show me how: {copy.help_url}")
        raise typer.Exit(code=1)
    except InstallError as e:
        failed(e.step, e)
        typer.echo(f"\nSetup failed during {e.step}:\n\n{e.message}")
        if e.action:
            typer.echo(f"\nWhat to do: {e.action}")
        raise typer.Exit(code=1)
    finally:
        events.flush()
    events.send("env_setup_succeeded", {"duration_sec": int(time.monotonic() - started),
                                        **provider.take_setup_telemetry()})
    report_local_name(events)
    events.flush()
    _open_at_login_once(root)


def _sign_in_vm() -> None:
    """The VM's own Eggie account, when this computer is signed in: one Approve
    click in the browser. Setup goes on whatever the answer."""
    from host.desktop.vm_sign_in import sign_in_vm

    not_signed_in = ("The VM is not signed in to your Eggie account yet. "
                     "Setup goes on; sign in later in its console.")

    def opened(url: str) -> None:
        typer.echo(f"Press Approve in the browser page that just opened: {url}")
        _open_url(url)

    try:
        if not _cloud_factory()[0].signed_in:
            return
        outcome = sign_in_vm(_client(), open_url=opened, sleep=_sleep,
                             monotonic=time.monotonic)
    except Exception as e:
        typer.echo(f"{not_signed_in} ({e})")
        return
    if outcome != "signed_in":
        typer.echo(not_signed_in)


def _open_at_login_once(root) -> None:
    from host.desktop.lifecycle import turn_on_autostart_once
    from host.desktop.settings import Settings

    try:
        turn_on_autostart_once(
            Settings(root / "settings.json"), available=getattr(sys, "frozen", False),
            enable=lambda: _desktop().set_autostart(True, sys.executable))
    except Exception as e:
        # The VM is installed; an unsaved flag is not a failed setup.
        typer.echo(f"Could not turn on open at login: {e}", err=True)


@app.command()
def uninstall(purge: bool = typer.Option(False, "--purge")):
    """Remove the VM and all cached data. Destroys every project inside it."""
    if not purge:
        typer.echo("This destroys the VM and every project inside it. "
                   "Re-run with --purge to confirm.")
        raise typer.Exit(code=1)
    from host.core.install import remove_downloads, remove_vm_data
    from host.providers import default_install_dir

    import sys as _sys
    provider = _provider()
    try:
        _desktop().set_autostart(False, _sys.executable)
    except Exception as e:
        # Whatever stops the login entry coming off (locked registry, already
        # gone) must not block removing the VM.
        typer.echo(f"Could not turn off open at login: {e}", err=True)

    destroy_error = None
    try:
        provider.destroy()
    except Exception as e:
        destroy_error = e

    install_dir = default_install_dir()
    root = install_dir.parent
    remove_vm_data(root, install_dir)
    remove_downloads(root)
    # Only a full uninstall forgets these; a reset keeps them on purpose.
    try:
        (root / "settings.json").unlink(missing_ok=True)
    except OSError as e:
        typer.echo(f"Could not remove the desktop settings: {e}", err=True)
    # No host-side state.db to remove any more: project state lives in the VM
    # at /opt/eggie/state.db and goes with the VM.

    if destroy_error is not None:
        typer.echo(f"The VM could not be removed ({destroy_error}). "
                   "Local data was cleaned up anyway.")
        raise typer.Exit(code=1)
    typer.echo("Removed.")


@app.command()
def selfcheck():
    """Verify bundled assets resolve on disk, the way the real code reads them.

    A frozen build can pass `version` while still missing a bundled asset —
    `version` never touches disk. This walks the same resolution each asset's
    real caller uses, so a packaging mistake (a bad PyInstaller `datas` entry)
    is caught by running the exe, not discovered by a user mid-setup.
    """
    from pathlib import Path
    from host.core.install import VERIFY_TEMPLATE
    import host.providers as _providers

    # Resolved from the modules that read them, not from this file: cli.py is
    # the frozen entry script, whose __file__ sits at the bundle root.
    checks = [
        ("host/provision/nginx-hello/docker-compose.yml",
         VERIFY_TEMPLATE / "docker-compose.yml"),
        ("host/providers/eggie.yaml", Path(_providers.__file__).parent / "eggie.yaml"),
    ]

    try:
        from host.desktop.__main__ import tray_icons, ui_dir
        checks.append(("host/desktop/ui", ui_dir() / "index.html"))
        icons = tray_icons()
        checks.append(("host/desktop/resources", icons.on_light))
        checks.append(("host/desktop/resources", icons.on_dark))
    except ImportError as e:
        # host.desktop.__main__ is itself one of the hidden-import modules
        # checked below -- if it can't even be imported, there is no ui_dir()
        # to call. Reported here in the same "->" shape as a real miss so
        # this loop never crashes instead of reporting; the module import
        # itself is still reported separately by the loop below.
        checks.append(("host/desktop/ui", Path(f"<{e}>")))
        checks.append(("host/desktop/resources", Path(f"<{e}>")))

    all_ok = True
    for label, path in checks:
        ok = path.is_file()
        all_ok = all_ok and ok
        typer.echo(f"{'OK' if ok else 'MISSING':<7} {label} -> {path}")

    # The desktop window is the host.desktop modules below, which PyInstaller
    # can only find through the spec's hiddenimports: cli.setup() reaches
    # host.desktop.__main__ through a function-local import, and it imports
    # the rest in turn, mostly function-locally too.
    # A bundle missing one launches, shows a Dock icon and dies on the first
    # draw -- which is exactly what this command exists to catch before a
    # user does. Reported the same way as the asset checks above (an
    # OK/MISSING line per item) rather than as an uncaught traceback, so the
    # two failure classes this command guards against read the same way.
    # Caught as ImportError, not the narrower ModuleNotFoundError: `api` does
    # `from .jobs import JobRegistry`, so a missing `jobs` fails `api`'s own
    # import too, but as a plain ImportError ("cannot import name..."), not a
    # ModuleNotFoundError -- both mean "not found in this bundle". A real bug
    # inside one of these modules (a RuntimeError, an AttributeError,
    # anything raised by the module's own code rather than by the import
    # machinery) is a different failure and still surfaces as a full
    # traceback, not as MISSING.
    import importlib
    for name in ("__main__", "api", "view", "jobs", "controller", "lifecycle",
                 "settings"):
        label = f"host.desktop.{name}"
        try:
            importlib.import_module(label)
        except ImportError as e:
            all_ok = False
            typer.echo(f"{'MISSING':<7} {label} -> {e}")
        else:
            typer.echo(f"{'OK':<7} {label}")

    raise typer.Exit(code=0 if all_ok else 1)


if __name__ == "__main__":
    app()
