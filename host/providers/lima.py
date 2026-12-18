from __future__ import annotations

# CONFIRMED ONCE, then still mostly UNVERIFIED. On 2026-09-15, on macOS
# 26.6.2 (build 25G83) arm64 with Lima 2.2.0, a VM created from this
# provider's `create()` against the pre-33571da revision of eggie.yaml
# booted under `vz`, ran the full engine bootstrap, and answered both
# declared portForwards (39080, 39099) -- confirmed after the fact, not by a
# controlled session anyone recorded as it happened. The full command trail
# is in git history.
# Still unrun anywhere: the `--cpus`/`--memory` flags `create()` passes,
# `forward()`/`forwards()` and the ssh control master
# they assume, `stop()`/`destroy()`, the uninstall path, whether
# eggie.yaml's `ssh.localPort` is honoured by Lima at all (the one VM
# inspected predates that field), the x86_64 image, and whether Rosetta is
# functional inside the guest -- `rosetta.enabled: true` only proved not to
# block boot.

import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path

from . import claude_ssh, lima_install, ssh_alias
from ..core.provider import (Access, AccessField, Completed, Diagnosis, CheckResult,
                             ProviderError, Runtime, SshSetupError)

LOOPBACK = "127.0.0.1"

# The value eggie.yaml's `ssh.localPort` requests -- not confirmed as what
# Lima actually binds. Not shown to the user for that reason (see
# _PORT_UNCONFIRMED below): the one VM this project has inspected predates
# the field, so whether Lima honours it is still an open question. Kept here
# only as the value asked for.
DECLARED_SSH_PORT = "39022"

# What the screen shows for Port before Lima has written its own ssh.config
# -- deliberately not DECLARED_SSH_PORT. Showing that number here would read
# as a live value a user could `ssh -p` with, and it may not even be the
# port Lima picks (the inspected VM ended up on a different one).
_PORT_UNCONFIRMED = "assigned when the virtual machine is created"

GIB = 1024 ** 3

# Where each coding agent's app lands, by runtime/agents/ id. None of these
# has been checked on a real Mac.
_AGENT_APPS = {
    "claude-code": ("Claude.app",),
    # The guide's screenshots show Codex inside the ChatGPT app.
    "codex": ("Codex.app", "ChatGPT.app"),
    "cursor": ("Cursor.app",),
    "antigravity": ("Antigravity.app",),
}


def vm_size(mem_bytes: int | None, ncpu: int | None) -> tuple[int, int]:
    """(cpus, memory GiB) for a new VM. Memory is half the Mac's, 4..16 GiB:
    two coding agents plus a dev server overflow a fixed 4 GiB. vCPUs reserve
    nothing under vz, so they get at least 4 when the Mac has them."""
    mem = max(4, min(16, (mem_bytes or 0) // GIB // 2))
    cpus = min(8, max(4, (ncpu or 0) // 2))
    if ncpu:
        cpus = min(cpus, ncpu)
    return cpus, mem


_SSH_KEYS = {"hostname": "Host", "port": "Port", "user": "User",
             "identityfile": "Identity file"}


def parse_ssh_config(text: str) -> dict[str, str]:
    """The four fields an editor's Remote-SSH dialog asks for.

    Lima writes this file when it creates the VM, and LimaProvider.forward()
    already hands the same path to `ssh -F`. Parsing it here gives that
    assumption a second reader: if Lima ever moves or renames it, the status
    screen says so in plain sight instead of a port forward failing quietly.
    """
    found: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        label = _SSH_KEYS.get(parts[0].lower())
        if label and label not in found:
            found[label] = parts[1].strip().strip('"')
    return found


# Host is a fact this project's own code guarantees, by construction --
# portForwards always binds it to LOOPBACK, and that much needs no VM to
# check. Port is different: Eggie requests it via eggie.yaml's
# `ssh.localPort`, but no run of this project has ever confirmed Lima honours
# that field rather than picking its own free port -- the one VM inspected so
# far predates the field entirely.
# User and Identity file are never configured anywhere: they are guesses at
# Lima's usual behaviour for a fresh guest account (`getpass.getuser()`,
# `_config/user`), and a host username Lima sanitizes when provisioning the
# guest (spaces, uppercase, unicode) makes the guess wrong. The fallback note
# below must say which kind of default each missing field is, not lump them
# together as "the values Eggie asks Lima for".
_CONFIGURED_LABELS = ("Host",)
_REQUESTED_LABELS = ("Port",)
_GUESSED_LABELS = ("User", "Identity file")
_ALL_LABELS = _CONFIGURED_LABELS + _REQUESTED_LABELS + _GUESSED_LABELS


def _join_and(labels: list[str]) -> str:
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return ", ".join(labels[:-1]) + f", and {labels[-1]}"


def _fallback_note(missing: list[str], *, config_exists: bool) -> str:
    """Names exactly which fields are shown from a default instead of from
    Lima's own ssh.config, so the screen never mixes real and guessed values
    with no indication which is which -- a truncated write or a future Lima
    format change can leave some fields present and others missing, not just
    all-or-nothing. A user reading this has not got a shell yet, so it says
    what to do about it in the same two sentences.
    """
    if not missing:
        return ""
    configured = [label for label in _CONFIGURED_LABELS if label in missing]
    requested = [label for label in _REQUESTED_LABELS if label in missing]
    guessed = [label for label in _GUESSED_LABELS if label in missing]
    clauses = []
    if configured:
        verb = "is" if len(configured) == 1 else "are"
        clauses.append(f"{_join_and(configured)} {verb} what Eggie asks Lima for")
    if requested:
        verb = "is" if len(requested) == 1 else "are"
        clauses.append(f"{_join_and(requested)} {verb} requested in eggie.yaml "
                       "but not confirmed until Lima writes its own ssh.config")
    if guessed:
        verb = "is" if len(guessed) == 1 else "are"
        clauses.append(f"{_join_and(guessed)} {verb} Lima's own usual default "
                       "and may not match once the virtual machine exists")
    lead = ("The virtual machine has not been started yet" if not config_exists
            else "Lima has not written all of its connection details yet")
    return f"{lead}, so " + "; ".join(clauses) + ". Run setup, then open this window again."


# Homebrew installs limactl here and puts neither prefix on the PATH an app
# launched from Finder is given -- LaunchServices starts one with
# /usr/bin:/bin:/usr/sbin:/sbin, and a GUI process inherits no shell profile.
# `which limactl` answering yes in a terminal is therefore not the question the
# setup window is asking, which is how it came to tell a user who had just run
# `brew install lima` to install Lima.
BREW_PREFIXES = ("/opt/homebrew/bin", "/usr/local/bin")


def default_data_root() -> Path:
    """Everything the host keeps for itself on this platform: the VM directory,
    the download cache and the managed Lima. The single literal -- the provider
    factory's default_install_dir() is derived from it, so the two cannot
    disagree about where setup put limactl."""
    return Path.home() / ".local" / "share" / "eggie"


def find_limactl(name: str = "limactl", *, which=shutil.which,
                 prefixes=BREW_PREFIXES, managed: Path | None = None) -> str:
    """Absolute path to limactl, or `name` unchanged if it was not found.

    The managed copy wins whenever it exists: setup installs a pinned version,
    and every assumption LimaProvider makes about Lima's on-disk layout is an
    assumption about that version. A user's Homebrew Lima is never removed,
    never upgraded and never used once ours is there -- the fallback below
    exists for one case, a source checkout that has never run setup.
    """
    if os.sep in name:
        return name             # an explicit path: a test, or a bundled copy
    if managed is not None and os.access(managed, os.X_OK):
        return str(managed)
    found = which(name)
    if found:
        return found
    for prefix in prefixes:
        candidate = os.path.join(prefix, name)
        if os.access(candidate, os.X_OK):
            return candidate
    return name


def _default_runner(argv):
    return subprocess.run(argv, capture_output=True)


class LimaProvider:
    def __init__(self, name="eggie-vm", config: Path | None = None,
                 limactl="limactl", runner=_default_runner,
                 lima_home: Path | None = None, data_root: Path | None = None,
                 mac_ver=None, machine=None, ssh_dir: Path | None = None,
                 claude_dir: Path | None = None, applications: Path | None = None):
        self.name = name
        self.config = Path(config) if config else None
        # A path, or a callable asked at every use: Lima is often installed
        # after the app built this provider, by setup here or in a terminal.
        self._limactl = limactl
        self._run = runner
        self.lima_home = Path(lima_home) if lima_home else Path.home() / ".lima"
        self.data_root = Path(data_root) if data_root else default_data_root()
        # The user's own ~/.ssh, where setup adds the `eggie` host. Injectable
        # so no test can edit the real one.
        self.ssh_dir = Path(ssh_dir) if ssh_dir else Path.home() / ".ssh"
        # Claude Code's ~/.claude, where Connect an agent adds the
        # "Eggie" SSH connection.
        # Next to the injected ~/.ssh by default, so a test that moves one
        # moves both.
        self.claude_dir = (Path(claude_dir) if claude_dir
                           else self.ssh_dir.parent / ".claude")
        # Injectable for the same reason Wsl2Provider's `facts` is: platform.mac_ver()
        # returns ('', ..., ...) on the Windows host this suite mostly runs on, so a
        # test exercising preflight()/is_supported() needs a real version to check
        # the >= 13 gate against.
        self._mac_ver = mac_ver or platform.mac_ver
        # Injectable for the same reason: platform.machine() on the Windows host
        # returns the Windows architecture, not the target macOS one.
        self._machine = machine or platform.machine
        self.applications = Path(applications) if applications else Path("/Applications")

    def _spawn(self, argv: list[str]) -> Completed:
        p = self._run(argv)
        return Completed(p.returncode,
                         (p.stdout or b"").decode("utf-8", "replace").strip("\n"),
                         (p.stderr or b"").decode("utf-8", "replace").strip("\n"))

    @property
    def limactl(self) -> str:
        return self._limactl() if callable(self._limactl) else self._limactl

    def _cmd(self, args: list[str]) -> Completed:
        return self._spawn([self.limactl, *args])

    def _list(self, args: list[str]) -> Completed | None:
        # None on a Mac with no Lima yet. Setup installs it, so that is a Mac
        # with no VM, not one whose VM is broken.
        try:
            return self._cmd(["list", *args])
        except FileNotFoundError:
            return None

    @staticmethod
    def _require(result: Completed, what: str, code: str) -> Completed:
        """Same contract as the WSL2 provider's: `_cmd()` returns a `Completed`
        and never raises, so a dropped result reports success for a VM that was
        never created. A caller must not be able to tell which platform it is
        on, and that includes how loudly a failure arrives."""
        if result.ok:
            return result
        detail = (result.stderr or result.stdout).strip()
        raise ProviderError(code, f"{what} (exit {result.returncode})"
                            + (f": {detail}" if detail else "."))

    def is_supported(self) -> Diagnosis:
        """What `eggie doctor` prints: the whole truth about this machine.

        Wider than preflight() on purpose, and the reverse of the WSL2
        provider, where preflight is the richer of the two. Setup installs Lima
        itself now, so preflight must not stop for it -- but a user running
        doctor still deserves to be told it is missing, and told that setup is
        what fixes it.
        """
        checks = list(self._os_checks())
        checks.append(self._lima_version_check())
        return Diagnosis(checks)

    def _lima_version_check(self) -> CheckResult:
        """The label claims a version (`f"Lima {LIMA_VERSION}"`), which this
        branch made load-bearing: every on-disk-layout assumption LimaProvider
        makes -- where `runtime()`'s install puts things, what `access()`
        parses -- is a 2.2.0 assumption. Checking only that *some* `limactl`
        is executable told a Mac with Homebrew Lima 1.x, and no managed copy,
        "Lima 2.2.0 ✓". Actually running it and matching the version string is
        the same check `lima_install._require_version` makes on a freshly
        downloaded binary.
        """
        label = f"Lima {lima_install.LIMA_VERSION}"
        from shutil import which
        present = os.access(self.limactl, os.X_OK) or which(self.limactl) is not None
        if not present:
            return CheckResult(label, False,
                               "run Eggie setup, which installs Lima for you")
        result = self._spawn([self.limactl, "--version"])
        output = f"{result.stdout} {result.stderr}"
        matches = result.ok and lima_install.LIMA_VERSION in output
        return CheckResult(
            label, matches,
            None if matches else
            "a different Lima is on this Mac; run Eggie setup, which "
            "installs the version this app was built for")

    def _os_checks(self):
        release = self._mac_ver()[0]
        head = release.split(".")[0]
        # "10.16" is not a real release: it's what a process without a
        # "supports macOS 11" manifest sees under SYSTEM_VERSION_COMPAT,
        # whatever the true OS is (11 or newer) -- so it is treated as
        # unparseable, like the "" platform.mac_ver() returns off macOS. A
        # version we cannot read is our ignorance about this Mac, not
        # evidence it is too old: get_provider() only returns this provider
        # on darwin at all, and vz is the real gate, failing later with its
        # own message if this machine truly cannot run it. Only a version
        # that parses AND reads below 13 is a dead end.
        parsed = int(head) if head.isdigit() and release != "10.16" else None
        ok = parsed is None or parsed >= 13
        # vz, which eggie.yaml asks for, is macOS 13+. The .pkg refuses to
        # install below that; a source checkout has nothing stopping it.
        yield CheckResult(
            f"macOS 13 or newer (found {release or 'unknown'})", ok,
            None if ok else
            "Eggie needs macOS 13 or newer; this Mac cannot run it",
            code=None if ok else "macos_too_old")

    def exists(self) -> bool:
        out = self._list(["--quiet"])
        return out is not None and self.name in [
            line.strip() for line in out.stdout.splitlines()]

    def running(self) -> bool:
        out = self._list(["--format", "{{.Status}}", self.name])
        return out is not None and out.ok and out.stdout.strip() == "Running"

    def create(self) -> None:
        if self.config is None:
            raise ValueError("config path is required to create the VM")
        cpus, memory = vm_size(*self._host_size())
        self._require(
            self._cmd(["start", f"--name={self.name}", "--tty=false",
                       f"--cpus={cpus}", f"--memory={memory}", str(self.config)]),
            f"the virtual machine '{self.name}' could not be created",
            "vm_create_failed")

    def _host_size(self) -> tuple[int | None, int | None]:
        out = self._spawn(["sysctl", "-n", "hw.memsize", "hw.ncpu"])
        values = out.stdout.split() if out.ok else []
        if len(values) != 2 or not all(v.isdigit() for v in values):
            return None, None
        return int(values[0]), int(values[1])

    def start(self) -> None:
        self._require(self._cmd(["start", self.name]),
                      f"the virtual machine '{self.name}' could not be started",
                      "vm_start_failed")
        # A runtime from before `ssh_deletekeys: false` still re-keys on every
        # boot; this keeps known_hosts in step until it updates.
        try:
            self._trust_host_keys()
        except Exception:
            pass    # SSH is a convenience; the VM itself started

    def stop(self) -> None:
        self._require(self._cmd(["stop", self.name]),
                      f"the virtual machine '{self.name}' could not be stopped",
                      "vm_stop_failed")

    def destroy(self) -> None:
        # Read first: `limactl delete` removes the ssh.config it is in.
        try:
            address = self._known_hosts_name(self._lima_ssh())
        except (OSError, ValueError):
            address = None
        self._require(self._cmd(["delete", self.name]),
                      f"the virtual machine '{self.name}' could not be removed",
                      "vm_remove_failed")
        try:
            ssh_alias.remove(self.ssh_dir / "config")
            if address:
                ssh_alias.forget(self.ssh_dir / "known_hosts", address, self._spawn)
        except (OSError, ValueError):
            pass    # a stale `eggie` host is harmless; the VM is what mattered
        try:
            claude_ssh.remove(self.claude_dir)
        except (OSError, ValueError):
            pass

    def recover(self, *, everything: bool = False) -> None:
        # Nothing outside this instance to restart, so `everything` is the same
        # forced restart. Nothing on this side raises VmUnresponsive yet.
        self._require(self._cmd(["stop", "--force", self.name]),
                      f"the virtual machine '{self.name}' could not be stopped",
                      "vm_stop_failed")
        self.start()

    recover_warning = "This forces the virtual machine to stop first. Nothing is deleted."

    def exec(self, argv: list[str], *, root: bool = False) -> Completed:
        prefix = ["sudo", *argv] if root else list(argv)
        return self._cmd(["shell", self.name, *prefix])

    # --- port forwarding ---
    #
    # Lima keeps an ssh control master for every running VM, and writes the
    # config that reaches it next to the VM's own state. `ssh -O forward` asks
    # that existing connection for one more tunnel, so there is no daemon to
    # supervise and nothing to clean up if the host process goes away. No
    # elevation: these are host ports the user already owns.

    def _ssh_config(self) -> Path:
        return self.lima_home / self.name / "ssh.config"

    def _lima_ssh(self) -> dict[str, str]:
        return parse_ssh_config(self._ssh_config().read_text())

    @staticmethod
    def _known_hosts_name(found: dict[str, str]) -> str:
        if "Port" not in found:
            raise SshSetupError("Lima has not written the SSH port")
        return ssh_alias.known_hosts_name(found.get("Host", LOOPBACK), found["Port"])

    def _trust_host_keys(self) -> None:
        """Replace known_hosts' entries for the VM's address with the keys
        the guest has now, read through `limactl shell`. That is exactly as
        much trust as Lima itself gives the VM: Lima's connection proves the
        user to the guest but skips host-key checking, so this does not
        defend against another local process already holding the port."""
        name = self._known_hosts_name(self._lima_ssh())
        keys = self._require(self.exec(["sh", "-c", "cat /etc/ssh/ssh_host_*_key.pub"]),
                             "the virtual machine's SSH host keys could not be read",
                             "ssh_setup_failed")
        ssh_alias.trust(self.ssh_dir / "known_hosts", name, keys.stdout, self._spawn)

    def ssh_shortcut(self):
        """The setup step that adds `Host eggie` to ~/.ssh/config and the
        VM's host keys to known_hosts -- see ssh_alias.py. Rewritten on every
        run: the values come from the ssh.config Lima writes on each start."""
        def write() -> str:
            user_config = self.ssh_dir / "config"
            try:
                ssh_alias.install(user_config, self._lima_ssh())
                self._trust_host_keys()
            except (OSError, ValueError, RuntimeError) as e:
                # Never fails setup: the VM works without it, and the status
                # screen still shows the full `ssh -F` command.
                return f"Could not add the '{ssh_alias.ALIAS}' host to {user_config}: {e}"
            return f"Connect with: ssh {ssh_alias.ALIAS}"

        return write

    # The agents the desktop app can connect to this VM by itself, by their
    # runtime/agents/ id. The console shows the guide's button only for these.
    agent_connections = ("claude-code",)
    # The ssh host coding agents reach this VM by (setup writes it).
    local_ssh_alias = ssh_alias.ALIAS

    def connect_agent(self, agent_id: str) -> str:
        """Point the agent at the VM. For Claude Code: an "Eggie" entry in its
        SSH connections naming the `eggie` alias, which is refreshed first
        so the entry never names a host that is missing or stale."""
        if agent_id not in self.agent_connections:
            raise ValueError(f"Eggie can't connect '{agent_id}' on this computer")
        ssh_alias.install(self.ssh_dir / "config", self._lima_ssh())
        self._trust_host_keys()
        claude_ssh.install(self.claude_dir)
        return "Claude Code now lists Eggie as an SSH connection."

    def agent_connected(self, agent_id: str) -> bool:
        """Whether connect_agent's entry is there, so the guide can skip the
        button. Only the entry: it says nothing about whether the agent uses it."""
        return agent_id == "claude-code" and claude_ssh.installed(self.claude_dir)

    def shell_argv(self, script: str) -> list[str]:
        """A login shell in the VM as its user, for a process the caller reads as it runs."""
        return [self.limactl, "shell", self.name, "bash", "-lc", script]

    def agent_app(self, agent_id: str) -> str | None:
        """The agent's app bundle, to open it from Eggie; None when it isn't installed."""
        for name in _AGENT_APPS.get(agent_id, ()):
            app = self.applications / name
            if app.is_dir():
                return str(app)
        return None

    def agent_installed(self, agent_id: str) -> bool:
        # The app, never a CLI on PATH: every guide and Open button needs the app.
        return self.agent_app(agent_id) is not None

    def open_agent(self, agent_id: str, local: bool = False) -> bool:
        app = self.agent_app(agent_id)
        if app is None:
            return False
        return self._spawn(["open", app]).ok

    # Which of the app's agent guides (`ui/agents/*/agent.json` steps) apply here.
    guide_os = "mac"

    def computer_name(self) -> str:
        """The name the Mac shows in Sharing settings, not its `.local` host name."""
        result = self._spawn(["scutil", "--get", "ComputerName"])
        name = result.stdout.strip() if result.ok else ""
        return name or socket.gethostname().removesuffix(".local")

    def _control(self, verb: str, guest_port: int, host_port: int) -> Completed:
        return self._spawn(["ssh", "-F", str(self._ssh_config()),
                            "-O", verb, "-L", f"{host_port}:{LOOPBACK}:{guest_port}",
                            f"lima-{self.name}"])

    def forward(self, guest_port: int, host_port: int) -> None:
        if guest_port == host_port:
            # Declared in eggie.yaml's portForwards and set up when the VM
            # starts; asking for it again would only fail as a duplicate.
            return
        # `-O forward` fails on a tunnel that already exists, and says so only
        # in prose, so cancelling first makes the pair idempotent by
        # construction rather than by matching an error string.
        self._control("cancel", guest_port, host_port)
        self._require(
            self._control("forward", guest_port, host_port),
            f"port {host_port} could not be forwarded to {guest_port} in the VM",
            "port_forward_failed")

    def unforward(self, guest_port: int, host_port: int) -> None:
        if guest_port == host_port:
            return
        # Not checked: ssh exits non-zero for a tunnel that is not there, and
        # releasing a forward nobody added is the expected case on cleanup.
        self._control("cancel", guest_port, host_port)

    def forwards(self) -> list[tuple[int, int]]:
        """Always empty, and that is the answer rather than a gap.

        The tunnels live in the control master, which dies with the VM, so a
        restart cannot leak one and there is nothing to release. The WSL2 twin
        has to enumerate because netsh stores its table in the registry.
        """
        return []

    def preflight(self) -> Diagnosis:
        """What setup gates on before it installs anything. Only facts about
        this computer that no step can change."""
        return Diagnosis(list(self._os_checks()))

    def access(self) -> Access:
        """What the status screen shows a user who wants a shell -- or a
        coding agent -- inside the VM. See parse_ssh_config() above for why
        this reads Lima's own ssh.config rather than shelling `limactl
        show-ssh` or hand-assembling the command from `self.name` alone."""
        config = self._ssh_config()
        try:
            found = parse_ssh_config(config.read_text())
            config_exists = True
        except OSError:
            found = {}
            config_exists = False
        missing = [label for label in _ALL_LABELS if label not in found]
        note = _fallback_note(missing, config_exists=config_exists)
        import getpass
        fields = (
            AccessField("Host", found.get("Host", LOOPBACK)),
            AccessField("Port", found.get("Port", _PORT_UNCONFIRMED)),
            AccessField("User", found.get("User", getpass.getuser())),
            AccessField("Identity file", found.get(
                "Identity file", str(self.lima_home / "_config" / "user"))),
        )
        if ssh_alias.installed(self.ssh_dir / "config"):
            command = f"ssh {ssh_alias.ALIAS}"
            remote = f"choose the '{ssh_alias.ALIAS}' host in an editor's Remote-SSH"
        else:
            command = f"ssh -F {config} lima-{self.name}"
            remote = "point an editor's Remote-SSH at these values"
        return Access(
            headline="Connect a coding agent",
            summary=("Your coding agent runs inside the virtual machine, where "
                     "Docker and the eggie command already are. Open a shell "
                     f"there with the command below, or {remote}."),
            command=command,
            fields=fields,
            note=note)

    def runtime(self) -> Runtime | None:
        def install(emit) -> None:
            # Returns nothing: a step's result is shown as its message.
            lima_install.install(self.data_root, on_progress=emit)

        return Runtime(f"Installing Lima {lima_install.LIMA_VERSION}", install)

    def apply_remedy(self, remedy: str, say) -> None:
        raise ValueError(f"unknown remedy: {remedy}")

    def reboot_required(self) -> bool:
        return False   # no OS features to enable; Lima needs no restart

    def take_setup_telemetry(self) -> dict[str, int]:
        return {}

    def reboot(self) -> None:
        """Restart macOS now.

        Through Apple Events rather than `shutdown -r`, which needs root: this
        prompts the user exactly as choosing Restart from the Apple menu does.
        Unreachable in practice -- reboot_required() is always False here --
        but the Protocol is satisfied honestly rather than with a pass.
        """
        self._run(["osascript", "-e", 'tell application "System Events" to restart'])

    # Nothing on macOS to turn on: the Virtualization framework is part of the
    # OS, so setup has no remediation step and no restart to gate on. Both
    # steps are dropped from the list rather than shown and skipped -- a Mac
    # user watching "Setting up Windows' Linux support" learns the wrong thing about
    # what this program is doing.
    remediable = False

    # Nothing the runtime installs on Lima waits for a reboot, and a Lima
    # restart costs most of a minute.
    restart_after_first_bootstrap = False

    def installer_asset(self, version: str) -> str:
        # The .pkg is built native-arch: an arm64 package refuses an Intel Mac.
        return f"EggieSetup-{version}-{self._machine()}.pkg"

    def launch_installer(self, path: Path) -> None:
        self._run(["open", str(path)])

    def register_resume(self, exe_path: str) -> None:
        """Nothing to resume: `reboot_required()` is always False here, so the
        gate never raises and setup never has to survive a restart."""

    def image(self):
        """No rootfs for the host to fetch.

        `images:` in eggie.yaml names the guest image and `limactl start`
        downloads and caches it, so the host has nothing to download and the
        install list drops its download step. None is the answer, not a URL
        nobody reads -- see `default_steps`.
        """
        return None

    @property
    def location(self) -> Path:
        """Where limactl keeps this VM. Not the host's install dir: Lima owns
        the disk image and its config, and `limactl delete` is what removes
        them."""
        return self.lima_home / self.name

    # Named for the user, in the finish message.
    terminal = "Terminal"
