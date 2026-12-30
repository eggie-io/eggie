import os
import re
import subprocess
from pathlib import Path

import yaml

from host.core import constants

# Anchored to this file, never to the working directory: a cwd-relative path
# scans nothing and fails (or passes) for the wrong reason when pytest runs
# elsewhere. Same rule as tests/test_no_platform_leak.py and the two
# import-boundary tests.
ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "runtime" / "install" / "install.sh"
# install.sh still writes this path directly; it stands in for a host
# constant that no longer exists.
STACK = f"{constants.GUEST_ROOT}/stack.yml"
STACK_YML = ROOT / "runtime" / "stack.yml"
TRANSFERS = f"{constants.GUEST_ROOT}/transfers"


def test_install_is_valid_bash():
    # `bash -n` parses without executing; catches syntax errors.
    result = subprocess.run(["bash", "-n", str(INSTALL)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_install_pins_docker_official_repo_not_docker_io():
    text = INSTALL.read_text()
    assert "download.docker.com" in text
    assert "docker.io" not in text


def test_install_writes_the_marker_path_the_host_checks():
    # The host treats a missing marker after a zero exit as a failed install;
    # two spellings would fail every install that actually worked.
    assert f"> {constants.RUNTIME_MARKER}" in INSTALL.read_text()


def test_install_guards_on_the_package_not_the_docker_binary():
    # Docker Desktop's WSL integration puts its own docker CLI on PATH. Guarding
    # on `command -v docker` skipped the install and then failed at
    # `systemctl enable` with "Unit file docker.service does not exist".
    code = [l for l in INSTALL.read_text().splitlines()
            if not l.lstrip().startswith("#")]
    assert any("dpkg -s docker-ce" in l for l in code)
    assert not any("command -v docker" in l for l in code)


# A word is being *run* only at the start of a line or right after a pipe,
# `&&`/`||`, `;`, `(`, `!`, or then/else/do. Anchoring on the line start alone
# missed `... || docker network create`, which is the same bug one operator in.
_BARE_DOCKER = re.compile(r"(?:^|[|&;(!]|\b(?:then|else|do)\s)\s*docker\b")


def test_install_scripts_invoke_docker_by_absolute_path():
    # A bare `docker` would reach Docker Desktop's CLI when its WSL integration
    # is on, sending this VM's containers to Desktop's engine instead.
    scripts = sorted(INSTALL.parent.rglob("*.sh"))
    assert INSTALL in scripts and len(scripts) > 5
    for script in scripts:
        for line in script.read_text().splitlines():
            if line.lstrip().startswith("#"):
                continue
            assert not _BARE_DOCKER.search(line.strip()), \
                f"bare docker invocation in {script.name}: {line.strip()}"


def test_install_leaves_root_home_before_running_as_an_account():
    commands = _commands()
    assert commands.index("cd /") < _index_of("lib/install-skills.sh")


def _commands() -> list[str]:
    """Executable lines only -- a comment mentioning `docker run traefik` must
    not satisfy or trip the assertions below."""
    return [l.strip() for l in INSTALL.read_text().splitlines()
            if l.strip() and not l.lstrip().startswith("#")]


def _index_of(needle: str) -> int:
    for i, line in enumerate(_commands()):
        if needle in line:
            return i
    raise AssertionError(f"install.sh has no line containing {needle!r}")


def test_install_brings_the_stack_up_with_compose_not_an_inline_container():
    # Traefik and the API are one compose stack now; an inline `docker run`
    # would start a Traefik outside it that compose can never upgrade or stop.
    commands = _commands()
    assert any(f"compose -f {STACK}" in l and " up -d" in l
               for l in commands)
    assert not any("docker run" in l for l in commands), "the inline traefik container is gone"
    assert not any("docker rm -f traefik" in l for l in commands)
    assert not any("traefik.yml" in l for l in commands)


def test_a_missing_architecture_is_not_reported_as_a_network_problem():
    # The failure an Apple Silicon user hits first: the API image is published
    # for amd64 only, the arm64 VM cannot pull it, and the daemon says "no
    # matching manifest". Reporting that as "the registry was unreachable.
    # Check the network connection or proxy" points at the one part of the
    # system that is working.
    text = INSTALL.read_text()
    assert "no matching manifest" in text and "no match for platform" in text, \
        "both spellings the daemon uses must be matched"
    arch_branch = text.split("no matching manifest")[1].split("else")[0]
    assert "architecture" in arch_branch
    assert "proxy" not in arch_branch, \
        "an architecture failure must not send the user to their network settings"
    assert "uname -m" in arch_branch, "say which architecture was asked for"


def test_the_pull_still_shows_its_progress_while_being_recorded():
    # Captured output alone would leave a multi-minute download silent; `tee`
    # is what keeps both.
    text = INSTALL.read_text()
    assert "pull 2>&1 | tee" in text


def test_install_always_pulls_before_bringing_the_stack_up():
    # Always pulling is the delivery decision: it is how an API update reaches
    # an already-bootstrapped VM. `up -d` alone would keep running a stale image.
    assert _index_of(f"compose -f {STACK} $SITE_STACK --profile tunnel pull") < _index_of(" up -d")


def test_only_an_explicit_switch_skips_the_pull():
    # scripts/dev.sh builds the images in the VM under a tag ghcr lacks, so its
    # install must not pull; every other install still must.
    commands = _commands()
    switch = _index_of('if [[ "${EGGIE_SKIP_PULL:-}" == 1 ]]; then')
    assert "else" in commands[switch + 2]
    assert switch < _index_of(f"compose -f {STACK} $SITE_STACK --profile tunnel pull")


def test_the_stack_comes_up_without_the_tunnel_profile():
    # The API starts the tunnel client only while a public URL is on.
    ups = [l for l in _commands() if f"compose -f {STACK}" in l and " up -d" in l]
    assert ups and not any("--profile" in l for l in ups)


def test_install_makes_opt_eggie_writable_before_the_api_starts():
    # The API runs as a non-root user whose only shared credential with the VM
    # is the docker group. Root-owned 0755 here means it cannot create
    # /opt/eggie/state.db, and `restart: always` then loops it forever.
    up = _index_of(" up -d")
    assert _index_of("chgrp") < up
    assert any("docker" in l for l in _commands() if "chgrp" in l), \
        "the group the API actually belongs to"
    # g+rwX is the line that grants the access; chgrp alone leaves 0755 and the
    # API still cannot create state.db. X, not x, so files stay non-executable.
    assert _index_of("g+rwX") < up
    assert _index_of("g+s") < up, \
        "setgid, or project directories the API creates lose the group"
    assert _index_of("mkdir -p " + constants.GUEST_PROJECTS) < _index_of("chgrp")
    assert TRANSFERS in _commands()[_index_of("mkdir -p " + constants.GUEST_PROJECTS)], \
        "transfers/ needs the group and setgid before the API makes in/ under it"


def test_install_guards_acl_on_the_package_before_using_setfacl():
    # Lima's Ubuntu image ships without the acl package.
    assert _index_of("dpkg -s acl") < _index_of("setfacl")
    assert any("apt-get install -y acl" in l for l in _commands())


def test_programs_in_the_vm_can_open_localhost_names():
    # curl resolves *.localhost itself; Python and Node ask the system.
    assert any("apt-get install -y libnss-myhostname" in l for l in _commands())


def test_an_update_goes_on_when_the_localhost_package_cannot_be_installed(tmp_path):
    script = INSTALL.read_text(encoding="utf-8")
    start = script.index("if (( ! SITE )) && ! dpkg -s libnss-myhostname")
    step = script[start:script.index("\nfi\n", start) + 4]
    for name in ("dpkg", "apt-get"):
        (tmp_path / name).write_text("#!/bin/sh\nexit 1\n")
        (tmp_path / name).chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", f"set -euo pipefail\nSITE=0\n{step}echo went on"],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"}, capture_output=True, text=True)
    assert result.stdout == "went on\n"
    assert "libnss-myhostname" in result.stderr


def test_projects_get_a_default_group_acl_after_the_sweep_and_before_the_api():
    # Containers and agents create under umask 022: without a default ACL,
    # which replaces the umask for new entries, their folders come out 2755.
    default = _index_of("setfacl -d -m g::rwx")
    assert "-type d" in _commands()[default], "only directories take a default ACL"
    # An import builds the tree in transfers/ and renames it into projects/.
    assert {constants.GUEST_PROJECTS, TRANSFERS} <= set(_commands()[default].split())
    assert _index_of("g+rwX") < default < _index_of(" up -d")


def test_each_login_account_gets_access_by_uid_not_only_by_group():
    # Lima's ssh control master opens before install adds the docker group,
    # and every session it multiplexes keeps the old group list.
    commands = _commands()
    recursive = _index_of('setfacl -R -P -m "u:$name:rwX" ' + constants.GUEST_PROJECTS)
    default = _index_of('setfacl -d -m "u:$name:rwx"')
    token = _index_of(f'setfacl -m "u:$name:r" {constants.GUEST_TOKEN}')
    loop = _index_of('usermod -aG docker "$name"')
    assert all(loop < i < _index_of("done < <(accounts)")
               for i in (recursive, default, token))
    assert "-type d" in commands[default]
    assert {constants.GUEST_PROJECTS, TRANSFERS} <= set(commands[default].split())
    # After the last chmod of the token: chmod rewrites the ACL mask.
    assert _index_of(f"chmod 640 {constants.GUEST_TOKEN}") < token


def test_install_writes_the_marker_last():
    commands = _commands()
    marker = _index_of(f"> {constants.RUNTIME_MARKER}")
    assert marker > _index_of('lib/install-skills.sh')
    assert marker >= len(commands) - 2, "nothing that can fail may run after the marker"


def test_a_failed_reinstall_does_not_leave_the_previous_marker_standing():
    # The runtime dir, stack and skills are already replaced by the time any
    # Docker step could fail; the old marker must not go on claiming success.
    commands = _commands()
    rm_marker = _index_of(f"rm -f {constants.RUNTIME_MARKER}")
    assert rm_marker < _index_of("dpkg -s docker-ce")
    write_marker = _index_of(f"> {constants.RUNTIME_MARKER}")
    assert write_marker >= len(commands) - 2, "nothing that can fail may run after the marker"


def test_install_has_no_early_exit_of_its_own():
    # get.sh decides whether to install; the old marker's early `exit 0` left
    # here would turn every repair into a silent no-op.
    assert "exit 0" not in _commands()


def test_skills_cli_is_pinned():
    assert re.search(r"^SKILLS_CLI=skills@\d+\.\d+\.\d+$", INSTALL.read_text(), re.M), \
        "an unpinned skills CLI changes the install without a release"


def test_the_skills_install_from_their_own_repository():
    # Shipping them in the tarball is what kept the skills entangled with the
    # runtime: `add` was doing the filing while the tarball did the
    # distributing. The argument must be a remote source, not a local path.
    script = (ROOT / "runtime" / "install" / "install.sh").read_text()
    assert "eggie-io/eggie-skills" in script
    assert "$RUNTIME_DIR/skills" not in script
    assert "$INSTALL_DIR/skills" not in script


def test_the_skills_source_is_overridable():
    # Pinning a ref must be a value change, not a code change.
    script = (ROOT / "runtime" / "install" / "install.sh").read_text()
    assert "${EGGIE_SKILLS_SOURCE:-" in script


def test_skills_are_installed_per_account_by_the_retrying_helper():
    # A single npx call here is what failed installs on one bad npm download;
    # the helper retries and is the only place that may run npx.
    script = INSTALL.read_text()
    assert 'bash "$INSTALL_DIR/lib/install-skills.sh" "$name" "$home" "$SKILLS_CLI" "$SKILLS_SOURCE"' in script
    assert "npx" not in "\n".join(_commands())


def test_a_repair_or_a_new_token_recreates_the_api():
    # The API reads its token once at startup; `up -d` leaves it running.
    # The service key is derived from stack.yml, not hardcoded "api" here too
    # -- the same way tests/runtime/cli/test_boundaries.py derives the CLI's
    # restart_api() -- so a rename of stack.yml's service key alone fails this
    # test instead of leaving install.sh silently recreating a service that
    # no longer exists.
    services = yaml.safe_load(STACK_YML.read_text())["services"]
    (api_key,) = [name for name, svc in services.items()
                  if "eggie-api" in svc.get("image", "")]
    commands = _commands()
    recreate = _index_of(f"--force-recreate {api_key}")
    # The API must start exactly once: the plain `up -d` that follows leaves it alone.
    (plain,) = [i for i, l in enumerate(commands) if l.endswith("$SITE_STACK up -d")]
    assert recreate < plain
    condition = commands[recreate - 1]
    assert "TOKEN_CREATED" in condition and "REPAIR" in condition, condition


def test_install_generates_the_token_only_if_absent():
    # Bootstrap re-runs are normal (idempotency by design); regenerating the
    # token on every run would invalidate a credential the host is already
    # holding.
    assert "[[ ! -s " + constants.GUEST_TOKEN + " ]]" in INSTALL.read_text()


def test_install_generates_the_token_without_a_sigpipe_trap():
    # tr fed straight from /dev/urandom never terminates on its own; bounding
    # its output with a downstream `head -c` kills it with SIGPIPE the moment
    # head stops reading, and `set -o pipefail` then fails the whole script
    # for a byte count that was never wrong. Bounding /dev/urandom itself at
    # the head of the pipeline avoids the trap entirely.
    text = INSTALL.read_text()
    assert "head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \\n'" in text
    assert "tr -dc" not in text


def test_install_writes_the_token_before_the_stack_comes_up():
    commands = _commands()
    token_write = _index_of(constants.GUEST_TOKEN)
    assert token_write < _index_of(" up -d")


def test_install_writes_the_token_after_the_permissions_sweep_widens_it():
    # A mode-600 token written before `chmod -R g+rwX /opt/eggie` comes out
    # group-readable; written after, its own chmod is the last word.
    commands = _commands()
    token_write = _index_of(f"[[ ! -s {constants.GUEST_TOKEN} ]]")
    assert _index_of("g+rwX") < token_write


def test_install_reasserts_a_narrow_mode_on_the_token_after_writing_it():
    commands = _commands()
    chmod = _index_of(f"chmod 640 {constants.GUEST_TOKEN}")
    assert chmod > _index_of(f"[[ ! -s {constants.GUEST_TOKEN} ]]")
    assert chmod < _index_of(" up -d")


def test_install_creates_the_token_at_a_narrow_mode_from_the_start():
    # A plain `>` redirect creates the file under root's umask (644) before
    # any later chmod narrows it, leaving a window where it is
    # world-readable. `install -m` sets the mode at creation instead.
    commands = _commands()
    create = _index_of(f"install -m 640 /dev/null {constants.GUEST_TOKEN}")
    assert create > _index_of(f"[[ ! -s {constants.GUEST_TOKEN} ]]")
    assert create < _index_of(f"head -c 32 /dev/urandom")


def test_install_chgrps_the_token_to_docker():
    # The other half of the 640/docker permission model: without this, the
    # token's group stays whatever `install`/root's process defaults to,
    # which the API's own group membership may not be.
    commands = _commands()
    chgrp = _index_of(f"chgrp docker {constants.GUEST_TOKEN}")
    assert chgrp < _index_of(" up -d")
    assert chgrp < _index_of(f"chmod 640 {constants.GUEST_TOKEN}")


def test_install_writes_this_vms_real_docker_gid_for_the_stack():
    # stack.yml's group_add defaults to 999 and the image bakes in 999, but the
    # chgrp above uses whatever GID this VM's docker group actually has. On a VM
    # where they differ the API can write neither /opt/eggie nor the socket
    # -- the same crash-loop the chgrp exists to prevent, one step over.
    commands = _commands()
    env_line = _index_of(f"{constants.GUEST_ROOT}/.env")
    assert env_line < _index_of(" up -d"), "compose reads .env when it starts"
    assert any("EGGIE_DOCKER_GID" in l for l in commands)
    assert any("getent group docker" in l for l in commands), \
        "the GID must be read from the VM, not assumed"
    assert not any(re.search(r"EGGIE_DOCKER_GID=[0-9]", l) for l in commands), \
        "a literal GID is the bug this guards against"


def test_install_records_the_image_version_the_stack_pulls():
    # stack.yml names no version of its own; the release tag is the only copy.
    commands = _commands()
    assert any("lib/image-version.sh" in l and "$REF" in l for l in commands)
    assert any("EGGIE_VERSION=" in l and f"{constants.GUEST_ROOT}/.env" in l for l in commands)


def test_install_gets_the_github_cli_from_githubs_own_repo():
    # Ubuntu 24.04 ships no gh at all, and the third-party mirrors that carry
    # one lag releases badly. cli.github.com is the only source that is both
    # current and published for amd64 and arm64 -- the VM is arm64 under Lima.
    commands = _commands()
    assert any("cli.github.com" in l for l in commands)
    assert any(re.search(r"apt-get install -y( .*)? gh\b", l) for l in commands), \
        "gh must come from the apt repo, not a downloaded tarball"


def test_install_guards_gh_on_the_package_not_the_binary():
    # Same trap as docker-ce: a gh on PATH from somewhere else would skip the
    # install and leave the repo unconfigured for every later upgrade.
    code = _commands()
    assert any("dpkg -s gh" in l for l in code)
    assert not any("command -v gh" in l for l in code)


def test_the_github_cli_repo_is_signed_by_its_keyring():
    # An unsigned apt source lets anything that can answer for cli.github.com
    # install a root-run package into the VM.
    (source_line,) = [l for l in _commands() if "cli.github.com/packages stable" in l]
    assert "signed-by=/etc/apt/keyrings/" in source_line
    assert "trusted=yes" not in source_line
    assert "arch=$(dpkg --print-architecture)" in source_line, \
        "the VM is arm64 under Lima and amd64 under WSL2"


def test_a_github_cli_failure_is_reported_and_stops_the_install():
    # provider.exec() never raises and install.sh runs behind a bootstrap that
    # only re-checks runtime.version -- a silently skipped gh would look installed.
    text = INSTALL.read_text()
    gh_block = text.split("dpkg -s gh")[1].split("node_ok()")[0]
    assert gh_block.count("exit 1") == 2, "both the keyring and the apt failure must stop"
    assert "cli.github.com" in gh_block and ">&2" in gh_block


def test_install_reasserts_the_github_file_modes_after_the_permission_sweep():
    text = INSTALL.read_text()
    sweep = text.index("chmod -R g+rwX /opt/eggie")
    assert text.index("chmod 600 /opt/eggie/github/token") > sweep
    assert "install -d -m 2770 -o root -g docker /opt/eggie/github" in text


def test_install_enables_the_github_path_unit_and_applies_before_the_marker():
    text = INSTALL.read_text()
    assert "systemctl enable --now eggie-github.path" in text
    # The oneshot service, not the script directly: the call still blocks,
    # runs stay serialized, and the unit's environment is clean.
    apply = text.index("systemctl start eggie-github.service")
    assert apply < text.index(f"> {constants.RUNTIME_MARKER}")


def test_install_trusts_repositories_owned_by_the_api():
    assert "safe.directory '*'" in INSTALL.read_text()


def test_the_agent_instructions_never_ask_for_a_github_login():
    text = (ROOT / "runtime" / "instructions" / "eggie.md").read_text()
    text_joined = " ".join(text.split())
    assert "Connect GitHub" in text
    assert "do not run `gh auth login`" in text_joined
    assert "read the user the code it prints" not in text_joined


def test_install_records_how_agents_reach_the_vm_before_the_marker():
    text = INSTALL.read_text()
    record = text.index("/opt/eggie/connect.json")
    assert record < text.index("> /opt/eggie/runtime.version")
    assert "/proc/sys/kernel/osrelease" in text and "/mnt/lima-cidata" in text


def test_install_enables_the_boot_update_without_running_it_now():
    # Starting it here would run an update inside every install.
    text = INSTALL.read_text()
    assert "systemctl enable eggie-update.service" in text
    assert "enable --now eggie-update.service" not in text
    assert "start eggie-update" not in text


def test_the_boot_update_never_holds_up_boot():
    # A oneshot unit orders multi-user.target after the whole update.
    unit = (ROOT / "runtime" / "install" / "systemd" / "eggie-update.service").read_text()
    assert "Type=exec" in unit
    assert "Type=oneshot" not in unit


def test_install_ships_the_shell_start_directory_snippet():
    # A wrong source path here installs nothing, and shells quietly open in $HOME.
    match = re.search(r'install -m 644 "\$INSTALL_DIR/(\S+)" /etc/profile\.d/eggie-cwd\.sh',
                      INSTALL.read_text())
    assert match, "install.sh does not install /etc/profile.d/eggie-cwd.sh"
    assert (INSTALL.parent / match.group(1)).is_file()


def test_install_keeps_ssh_host_keys_across_reboots():
    # Lima declares a new cloud-init instance on every boot, and cloud-init
    # then regenerates the host keys unless told not to.
    match = re.search(r'install -m 644 "\$INSTALL_DIR/(\S+)" /etc/cloud/cloud\.cfg\.d/',
                      INSTALL.read_text())
    assert match, "install.sh does not install the cloud-init drop-in"
    drop_in = INSTALL.parent / match.group(1)
    assert "ssh_deletekeys: false" in drop_in.read_text().splitlines()
    # Never on a cloud VM: a disk cloned from it must get keys of its own.
    guard = INSTALL.read_text()[:match.start()].rsplit("\n", 2)[-2]
    assert "/mnt/lima-cidata" in guard


def test_install_enables_the_agent_runner_and_queues_it_before_the_marker():
    text = INSTALL.read_text()
    assert "systemctl enable --now eggie-agents.path" in text
    assert "install -d -m 2770 -o root -g docker /opt/eggie/agent-status" in text
    # --no-block: waiting would hold update.lock for as long as a requested setup runs.
    start = "systemctl start --no-block eggie-agents.service"
    assert text.index(start) < text.index(f"> {constants.RUNTIME_MARKER}")


def test_the_agent_instructions_check_for_the_vm_by_the_projects_folder():
    # Not runtime.version: install removes it until it finishes, and an agent
    # started during a boot update would refuse to work inside the VM.
    text = (ROOT / "runtime" / "instructions" / "eggie.md").read_text()
    assert f"test -d {constants.GUEST_PROJECTS}" in text


def test_install_builds_the_guest_cli_from_its_package_before_installing_it():
    # The CLI is a package; the VM gets one stdlib-only executable built from
    # it. The build must precede the install, and the install must set 755 so
    # every login account can run it.
    commands = _commands()
    build = _index_of("python3 -m zipapp")
    assert '"$RUNTIME_DIR/cli"' in commands[build]
    assert "-m \"eggie_cli.cli:run\"" in commands[build]
    assert "-p \"/usr/bin/env python3\"" in commands[build]
    installed = _index_of("/usr/local/bin/eggie")
    assert build < installed
    assert commands[installed].startswith("install -m 755 ")
    assert not any("cli/eggie.py" in l for l in commands)


SITE_ENV = f"{constants.GUEST_ROOT}/site.env"


def test_install_reads_site_env_before_writing_the_compose_env():
    commands = _commands()
    assert _index_of(f"source {SITE_ENV}") < _index_of(f"{constants.GUEST_ROOT}/.env")


def test_install_appends_the_site_lines_after_writing_env():
    # .env is rewritten on every run (the docker GID and image version); the
    # site lines must follow in the same run or a repair drops site mode.
    commands = _commands()
    write = _index_of(f"EGGIE_VERSION=%s")
    append = _index_of("EGGIE_API_BIND=127.0.0.1")
    assert write < append < _index_of(" up -d")
    (line,) = [l for l in commands if "EGGIE_DOMAIN=%s" in l]
    assert "EGGIE_EDGE_BIND=127.0.0.1" in line, "the plain-HTTP probe port must stay on loopback on a site"
    assert sum("EGGIE_EDGE_BIND" in l for l in commands) == 1, "a local install must not write it"
    assert any("EGGIE_DOMAIN=%s" in l and ">> " in l for l in commands), \
        "the site domain becomes EGGIE_DOMAIN by appending, never by rewriting"


def test_a_site_hands_its_service_urls_to_the_api_container():
    # .env is rewritten on every run, so the service URLs must be appended in the
    # same site block, and stack.yml must pass them on, or the API calls production.
    commands = _commands()
    for name in ("EGGIE_CLOUD_URL", "EGGIE_WEB_URL"):
        (line,) = [l for l in commands if f"'{name}=%s" in l]
        assert ">> /opt/eggie/.env" in line
        assert _index_of("EGGIE_VERSION=%s") < _index_of(f"'{name}=%s") < _index_of(" up -d")
    api_env = yaml.safe_load(STACK_YML.read_text())["services"]["api"]["environment"]
    assert "EGGIE_CLOUD_URL=${EGGIE_CLOUD_URL:-}" in api_env
    assert "EGGIE_WEB_URL=${EGGIE_WEB_URL:-}" in api_env


def test_every_stack_compose_command_carries_the_site_override():
    stack_lines = [l for l in _commands() if f"compose -f {STACK}" in l]
    assert len(stack_lines) >= 3, stack_lines
    assert all("$SITE_STACK" in l for l in stack_lines), stack_lines


def test_the_site_override_is_the_one_shipped_next_to_stack_yml():
    (line,) = [l for l in _commands() if 'SITE_STACK="-f' in l]
    assert line.endswith('stack.site.yml"')
    assert (STACK_YML.parent / "stack.site.yml").is_file()


def test_install_creates_the_edge_directory_the_api_writes_and_traefik_reads():
    text = INSTALL.read_text()
    assert "install -d -m 2770 -o root -g docker /opt/eggie/edge" in text
    assert "tls.yml" not in text


def test_install_records_a_site_as_its_own_vm_kind():
    text = INSTALL.read_text()
    assert "vm=site" in text
    assert text.index("vm=site") < text.index("/opt/eggie/connect.json")


def test_install_lets_the_api_read_the_seeded_account_file_before_the_stack_starts():
    # cloud-init writes it as root; the API runs as a docker-group user and
    # must both read and delete it.
    commands = _commands()
    chgrp = _index_of("chgrp docker /opt/eggie/account.json")
    assert chgrp > _index_of("g+rwX")
    assert chgrp < _index_of(" up -d")
    assert _index_of("chmod 640 /opt/eggie/account.json") < _index_of(" up -d")


def test_install_puts_the_certificate_keys_back_to_0600_after_the_sweep():
    # The sweep's g+rwX widens a key the API wrote on an earlier boot.
    assert _index_of("find /opt/eggie/edge -name key.pem -type f -exec chmod 600 {} +") > _index_of("g+rwX")


def test_only_a_site_install_enables_the_metadata_guard():
    # The local VM has no metadata service; a droplet's serves the account token's user data.
    text = INSTALL.read_text()
    (block,) = re.findall(r"# 7b\..*?\nfi\n", text, re.S)
    assert "systemctl enable --now eggie-metadata-guard.service" in block
    assert block.index("if (( SITE ))") < block.index("eggie-metadata-guard")
    assert text.count("eggie-metadata-guard") == block.count("eggie-metadata-guard")


def test_every_install_enables_the_reaper_and_keeps_its_settings():
    # Local VMs pile up Desktop sessions too, so it is not a site-only step; a
    # rewritten env file would undo IDLE_MIN/DRY set by hand on a machine.
    text = INSTALL.read_text()
    (block,) = re.findall(r"# 11d\..*?enable --now eggie-claude-reaper\.timer\n", text, re.S)
    assert "SITE" not in block
    assert "if [[ ! -f /opt/eggie/claude-reaper.env ]]" in block


def test_the_wsl_account_exists_before_accounts_are_provisioned():
    # Created after step 10, the account would miss the docker group, its
    # ACLs and the skills until the next install.
    assert _index_of("lib/wsl-user.sh") < _index_of("done < <(accounts)")


def test_install_enables_the_update_units_but_never_starts_the_updater():
    text = INSTALL.read_text()
    assert "install -d -m 2770 -o root -g docker /opt/eggie/update" in text
    marker = text.index(f"> {constants.RUNTIME_MARKER}")
    for unit in ("eggie-update-now.path", "eggie-update-check.timer"):
        assert text.index(f"systemctl enable --now {unit}") < marker
    # Starting it here would run an update inside this install.
    assert "start eggie-update-now" not in text


def test_the_update_scripts_are_valid_bash():
    for name in ("update-check.sh", "update-now.sh"):
        script = INSTALL.parent / "lib" / name
        assert subprocess.run(["bash", "-n", str(script)]).returncode == 0, name


def _run_block(tmp_path, start: str, end: str, **fakes):
    """Runs install.sh from the line starting `start` through the next line equal to `end`."""
    lines = INSTALL.read_text().splitlines()
    first = next(i for i, l in enumerate(lines) if l.startswith(start))
    last = next(i for i in range(first, len(lines)) if lines[i] == end)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in fakes.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body)
        (bin_dir / name).chmod(0o755)
    script = "set -euo pipefail\nSITE_STACK=\n" + "\n".join(lines[first:last + 1])
    return subprocess.run(
        ["bash", "-c", script.replace("/usr/bin/docker", str(bin_dir / "docker"))],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True, text=True)


def test_a_failed_pull_ends_with_the_registrys_own_error(tmp_path):
    # The host keeps stderr only, and the pull's output goes to stdout.
    error = "Error response from daemon: Get https://ghcr.io/v2/: x509: certificate signed by unknown authority"
    result = _run_block(tmp_path, 'if [[ "${EGGIE_SKIP_PULL:-}" == 1 ]]', "fi",
                        docker=f"echo ' api Pulling' >&2\necho '{error}' >&2\nexit 1\n")
    assert result.returncode == 1
    assert result.stderr.splitlines()[-1] == error


def test_docker_not_starting_ends_with_dockers_own_error(tmp_path):
    cause = "failed to start daemon: Error initializing network controller: iptables failed"
    result = _run_block(
        tmp_path, "if ! systemctl enable --now docker", "fi",
        systemctl="echo 'Job for docker.service failed. See journalctl -xeu docker.service' >&2\nexit 1\n",
        journalctl=f"echo '{cause}'\necho 'docker.service: Failed with result exit-code.'\n")
    assert result.returncode == 1
    assert result.stderr.splitlines()[-1] == f"Docker did not start: {cause}"


def test_docker_not_starting_is_still_a_plain_failure_without_a_journal(tmp_path):
    result = _run_block(tmp_path, "if ! systemctl enable --now docker", "fi",
                        systemctl="exit 1\n", journalctl="exit 1\n")
    assert result.returncode == 1
    assert "Docker did not start" in result.stderr
