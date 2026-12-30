#!/usr/bin/env bash
# Installs the runtime into this VM. Run as root by get.sh from the unpacked
# runtime/install directory; re-running it is safe.
set -euo pipefail

INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_DIR="$(dirname "$INSTALL_DIR")"
# WSL execs start us in /root, and `runuser` keeps the cwd: a command run as an
# account there fails on a directory it cannot enter (npx: `spawn sh EACCES`).
cd /

REF="${1:?usage: install.sh <runtime ref> [--repair]}"
REPAIR=0
if [[ "${2:-}" == --repair ]]; then
  REPAIR=1
fi

# Site mode: a server with its own hostnames; get.sh wrote the file. The
# override puts Traefik on 443 with TLS; $SITE_STACK is expanded unquoted on
# purpose so an empty value adds nothing.
SITE=0
SITE_STACK=""
if [[ -s /opt/eggie/site.env ]]; then
  source /opt/eggie/site.env
  SITE=1
  SITE_STACK="-f $RUNTIME_DIR/stack.site.yml"
fi
SKILLS_CLI=skills@1.5.26
# The repository only. Which commit of it a release installs is frozen into
# the release's api image and read in step 10 (lib/skills-source.sh).
SKILLS_SOURCE="${EGGIE_SKILLS_SOURCE:-eggie-io/eggie-skills}"
# Ubuntu 24.04's own nodejs is 18 and `npx skills` needs a newer one, so install from NodeSource.
# The NodeSource repo below follows this major.
NODE_MIN=24.0.0
TOKEN_CREATED=0

# A failed reinstall must not look installed; get.sh already resolved the ref.
rm -f /opt/eggie/runtime.version

export DEBIAN_FRONTEND=noninteractive

# 0. swap first, so the installs below already have it. Not fatal: the VM runs
# without it, only worse under memory pressure.
bash "$INSTALL_DIR/lib/swap.sh" /swapfile /etc/fstab || echo "could not add swap to this machine" >&2

# 1. docker-ce from the official repo.
# Guard on the package, not on `command -v docker`: Docker Desktop's WSL
# integration puts its own docker CLI on PATH, which made this skip the install
# and then fail at `systemctl enable` with no docker.service.
if ! dpkg -s docker-ce >/dev/null 2>&1; then
  if ! { apt-get update && apt-get install -y ca-certificates curl; }; then
    echo "could not install Docker: download.docker.com or the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
  install -m 0755 -d /etc/apt/keyrings
  if ! curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
      -o /etc/apt/keyrings/docker.asc; then
    echo "could not install Docker: download.docker.com or the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  if ! { apt-get update && apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin; }; then
    echo "could not install Docker: download.docker.com or the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
fi

# setfacl, for steps 4 and 10. Lima's Ubuntu image ships without it.
if ! dpkg -s acl >/dev/null 2>&1; then
  if ! { apt-get update && apt-get install -y acl; }; then
    echo "could not install acl: the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
fi

# Lets every program in the VM open <name>.localhost, a project's address when
# the network refuses the usual one. Not fatal: browsers do not need it.
if (( ! SITE )) && ! dpkg -s libnss-myhostname >/dev/null 2>&1; then
  { apt-get update && apt-get install -y libnss-myhostname; } \
    || echo "could not install libnss-myhostname: programs in this machine may not open .localhost addresses" >&2
fi

# Absolute path throughout: if Docker Desktop's CLI is on PATH it would
# talk to Desktop's engine instead of this VM's dockerd.
test -x /usr/bin/docker || { echo 'docker-ce did not install /usr/bin/docker' >&2; exit 1; }

# 2. enable docker (systemd must be on — set via wsl.conf during create())
if ! systemctl enable --now docker; then
  # systemctl only points at the journal; dockerd's own error is the cause.
  docker_log="$(journalctl -u docker.service -n 40 --no-pager -o cat 2>/dev/null)" || true
  printf '%s\n' "$docker_log" >&2
  docker_error="$(grep -E 'failed to start|level=(fatal|error)' <<<"$docker_log" | tail -n 1)" || true
  echo "Docker did not start: ${docker_error:-its log gives no reason}" >&2
  exit 1
fi

# 3. edge network (idempotent)
/usr/bin/docker network inspect edge >/dev/null 2>&1 || /usr/bin/docker network create edge

# 4. project root, group-writable before anything starts.
# The API container runs as a non-root user, and its only shared credential
# with this VM is the docker group it joins via stack.yml's group_add -- so the
# group, not an image-specific uid the host would have to keep in sync, is what
# /opt/eggie opens up to. Anything in the docker group is already root-
# equivalent here, so this grants no access it did not have. setgid makes the
# project directories the API creates later inherit the group; without it the
# API cannot even open /opt/eggie/state.db and restart:always loops it.
mkdir -p /opt/eggie/projects /opt/eggie/transfers
chgrp -R docker /opt/eggie
chmod -R g+rwX /opt/eggie
find /opt/eggie -type d -exec chmod g+s {} +
# A container or a coding agent creates under umask 022, so what one makes in
# a project would come out 2755/644 and shut the others out. A default ACL
# replaces the umask for new entries, whoever makes them. The API does not
# lean on it for its own: it runs under umask 002 (eggie_api/__main__.py).
# transfers/ too: a pushed project is unpacked there, then renamed into projects/.
find /opt/eggie/projects /opt/eggie/transfers -type d -exec setfacl -d -m g::rwx {} +

# The GitHub token is the API's alone: the sweep above just widened it, so
# its modes are put back every run.
install -d -m 2770 -o root -g docker /opt/eggie/github
chmod 2770 /opt/eggie/github
[[ -e /opt/eggie/github/token ]] && chmod 600 /opt/eggie/github/token
[[ -e /opt/eggie/github/desired.json ]] && chmod 640 /opt/eggie/github/desired.json

# File secrets get the same treatment: the sweep opened them to the group,
# the API puts 0700/0444 back at each start. 00700 also drops the setgid bit.
if [[ -d /opt/eggie/secrets ]]; then
  find /opt/eggie/secrets -mindepth 1 -type d -exec chmod 00700 {} +
  find /opt/eggie/secrets -type f -exec chmod 0444 {} +
fi

# 5. this VM's real docker GID, for stack.yml's group_add.
# The chgrp above used whatever GID this VM's docker group has, while the API
# image bakes in 999 -- where those differ the API can write neither
# /opt/eggie nor the socket. Compose reads .env from the directory holding the
# compose file, so writing it here is all the wiring needed.
if ! DOCKER_GID="$(getent group docker | cut -d: -f3)" || [[ -z "$DOCKER_GID" ]]; then
  echo 'no docker group in this VM after installing docker-ce' >&2
  exit 1
fi
# The release tag is the only copy of the image version; stack.yml reads it from here.
# shellcheck disable=SC1091
[[ -s /opt/eggie/runtime.env ]] && source /opt/eggie/runtime.env
if ! IMAGE_VERSION="$(bash "$INSTALL_DIR/lib/image-version.sh" "$REF" "${EGGIE_RUNTIME_REPO:-https://github.com/eggie-io/eggie}")"; then
  exit 1
fi
printf 'EGGIE_DOCKER_GID=%s\nEGGIE_VERSION=%s\n' "$DOCKER_GID" "$IMAGE_VERSION" > /opt/eggie/.env
if (( SITE )); then
  # The console answers on the site host, projects live under the site
  # domain, and the bearer port stays off the public interface.
  printf 'EGGIE_SITE_HOST=%s\nEGGIE_DOMAIN=%s\nEGGIE_API_BIND=127.0.0.1\nEGGIE_EDGE_BIND=127.0.0.1\n' "$EGGIE_SITE_HOST" "$EGGIE_SITE_DOMAIN" >> /opt/eggie/.env
  # Unset means production, the API's own default.
  if [[ -n "${EGGIE_CLOUD_URL:-}" ]]; then printf 'EGGIE_CLOUD_URL=%s\n' "$EGGIE_CLOUD_URL" >> /opt/eggie/.env; fi
  if [[ -n "${EGGIE_WEB_URL:-}" ]]; then printf 'EGGIE_WEB_URL=%s\n' "$EGGIE_WEB_URL" >> /opt/eggie/.env; fi
fi

# 6. the shared secret between the host and the API.
# Only if absent: bootstrap re-runs are normal, and regenerating it every
# time would invalidate a token the host is already holding. Must land
# before the API starts, and after the chmod sweep above or its mode gets
# widened along with everything else.
# The pipeline reads exactly 32 bytes from /dev/urandom before anything
# downstream sees them: bounding an infinite `tr < /dev/urandom` with a
# later `head -c` instead kills tr with SIGPIPE the moment head stops
# reading, and set -o pipefail then fails the whole script over a byte count
# that was never wrong.
if [[ ! -s /opt/eggie/api.token ]]; then
  TOKEN_CREATED=1
  # `install` sets the mode on creation, before any content lands in the
  # file -- a plain `>` redirect creates it under root's umask (644) first
  # and only narrows it on the next line, leaving it briefly world-readable.
  install -m 640 /dev/null /opt/eggie/api.token
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /opt/eggie/api.token
fi
# Root-owned but group-readable: the API's own uid is non-root, and docker
# group membership is already root-equivalent here (it owns the socket), so
# it is the group a credential the API itself must read has to grant.
# Reasserted every run, not just on first creation, so a pre-existing file
# from before this ever ran still ends up correct.
chgrp docker /opt/eggie/api.token
chmod 640 /opt/eggie/api.token

# 7. traefik, the API and the web page, as one compose stack.
# Always pull: this is how an API update reaches an already-provisioned VM,
# so both the first install and every update need the network.
# --profile tunnel: the first public URL must not wait on an image download.
install -m 644 "$RUNTIME_DIR/stack.yml" /opt/eggie/stack.yml

# 7a. site mode: where the API writes Traefik's file and the certificates.
if (( SITE )); then
  install -d -m 2770 -o root -g docker /opt/eggie/edge
  find /opt/eggie/edge -name key.pem -type f -exec chmod 600 {} +
fi

# 7b. site mode: project containers must not read the droplet's metadata service.
if (( SITE )); then
  install -m 644 "$INSTALL_DIR/systemd/eggie-metadata-guard.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now eggie-metadata-guard.service
fi

# A seed the service left before first boot; the API (docker group) imports
# and deletes it, so it needs the token's permission model, not root's.
if (( SITE )) && [[ -f /opt/eggie/account.json ]]; then
  chgrp docker /opt/eggie/account.json
  chmod 640 /opt/eggie/account.json
fi
# The output is kept as well as shown. An image with no build for this VM's
# architecture and a registry that cannot be reached fail the same way here and
# differ only in the daemon's wording -- and the two need opposite things from
# the user. Reporting "check your network and proxy" to someone whose registry
# answered perfectly sends them to inspect the one part that is working; on
# Apple Silicon, where an amd64-only image is the common case, that is the first
# thing they hit.
# EGGIE_SKIP_PULL=1 is scripts/dev.sh's: it built the images in this VM, under
# a tag ghcr does not have. `up -d` below still fetches any image that is missing.
if [[ "${EGGIE_SKIP_PULL:-}" == 1 ]]; then
  echo "EGGIE_SKIP_PULL=1: using the Eggie images already in this VM"
else
  PULL_LOG="$(mktemp)"
  if ! /usr/bin/docker compose -f /opt/eggie/stack.yml $SITE_STACK --profile tunnel pull 2>&1 | tee "$PULL_LOG"; then
    if grep -qiE 'no matching manifest|no match for platform' "$PULL_LOG"; then
      echo "could not pull the Eggie images: one of them is not published for" >&2
      echo "this machine's architecture ($(uname -m)). The registry answered" >&2
      echo "fine -- that image needs a build for this architecture." >&2
    else
      echo "could not pull the Eggie images. The download ended with:" >&2
      # The host keeps stderr only, and tee sent this to stdout.
      grep -v '^[[:space:]]*$' "$PULL_LOG" | tail -n 3 >&2 || true
    fi
    rm -f "$PULL_LOG"
    exit 1
  fi
  rm -f "$PULL_LOG"
fi
# The API reads its token once, at startup, and `up -d` leaves an unchanged
# container running, so a new token or a repair recreates it. That must be
# its only start: on a site it rotates its account seed at once, and a restart
# a second later can drop the reply to a rotation the service already made.
if (( TOKEN_CREATED || REPAIR )); then
  /usr/bin/docker compose -f /opt/eggie/stack.yml $SITE_STACK up -d --force-recreate api
fi
/usr/bin/docker compose -f /opt/eggie/stack.yml $SITE_STACK up -d

# 8. git for `eggie clone`, gh for GitHub work, Node for `npx skills`.
if ! dpkg -s git >/dev/null 2>&1; then
  if ! { apt-get update && apt-get install -y git; }; then
    echo "could not install git: the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
fi
# Codex sandboxes every shell command with bwrap. The codex that the Windows
# app installs into WSL ships without its bundled copy, so it needs this one.
if ! dpkg -s bubblewrap >/dev/null 2>&1; then
  if ! { apt-get update && apt-get install -y bubblewrap; }; then
    echo "could not install bubblewrap: the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
fi
# Ubuntu 24.04 strips capabilities inside unprivileged user namespaces, so bwrap
# cannot bring up loopback and every Codex command fails. WSL's kernel has no such
# switch. Every login account is root-equivalent here, so it protects next to nothing.
if [ -e /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]; then
  mkdir -p /etc/sysctl.d
  printf 'kernel.apparmor_restrict_unprivileged_userns = 0\n' > /etc/sysctl.d/60-eggie-userns.conf
  sysctl -q -p /etc/sysctl.d/60-eggie-userns.conf \
    || echo "could not allow user namespaces: Codex will not be able to run commands" >&2
fi
# Ubuntu 24.04 packages no gh, so this is GitHub's own repo. Its keyring ships
# dearmored, unlike NodeSource's, so no gpg and no gnupg dependency here.
# Guarded on the package rather than `command -v gh`: a gh reaching this VM from
# somewhere else -- a Docker Desktop mount, a user's own install -- would skip
# the repo too, and every later upgrade with it. That is the docker-ce trap.
if ! dpkg -s gh >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  if ! curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /etc/apt/keyrings/githubcli-archive-keyring.gpg; then
    echo "could not reach cli.github.com to install the GitHub CLI" >&2
    exit 1
  fi
  chmod a+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
    > /etc/apt/sources.list.d/github-cli.list
  if ! { apt-get update && apt-get install -y gh; }; then
    echo "could not install the GitHub CLI: cli.github.com or the Ubuntu package mirrors may be unreachable" >&2
    exit 1
  fi
fi

# The GitHub clone runs as the API's uid; the agents' accounts differ from it
# and are all docker-group, root-equivalent here, so the ownership check
# guards nothing. git 2.43 has no prefix form of this setting.
if ! git config --system --get-all safe.directory 2>/dev/null | grep -qxF '*'; then
  git config --system --add safe.directory '*'
fi

node_ok() {
  command -v node >/dev/null 2>&1 || return 1
  local have
  have="$(node -p 'process.versions.node')" || return 1
  [[ "$(printf '%s\n' "$NODE_MIN" "$have" | sort -V | head -n 1)" == "$NODE_MIN" ]]
}
if ! node_ok; then
  if ! command -v gpg >/dev/null 2>&1; then
    if ! { apt-get update && apt-get install -y gnupg; }; then
      echo "could not install gnupg: the Ubuntu package mirrors may be unreachable" >&2
      exit 1
    fi
  fi
  install -m 0755 -d /etc/apt/keyrings
  if ! curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
      | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg; then
    echo "could not reach NodeSource to install Node.js ${NODE_MIN%%.*}" >&2
    exit 1
  fi
  echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MIN%%.*}.x nodistro main" \
    > /etc/apt/sources.list.d/nodesource.list
  if ! { apt-get update && apt-get install -y nodejs; }; then
    echo "could not reach NodeSource to install Node.js ${NODE_MIN%%.*}" >&2
    exit 1
  fi
  node_ok || { echo "Node.js $NODE_MIN or newer did not install" >&2; exit 1; }
fi

# 9. the in-VM eggie command, the instructions every session loads, the shell's start
#    directory, and SSH host keys that outlive a reboot.
# One stdlib-only executable built from the package: the stock python3 runs
# the zip directly, so the guest gains no dependency.
cli_build="$(mktemp)"
python3 -m zipapp "$RUNTIME_DIR/cli" -m "eggie_cli.cli:run" -p "/usr/bin/env python3" -o "$cli_build"
install -m 755 "$cli_build" /usr/local/bin/eggie
rm -f "$cli_build"
if ! system_instructions="$(python3 "$INSTALL_DIR/lib/agents.py" --agents-dir "$RUNTIME_DIR/agents" instructions --system)"; then
  echo "the coding-agent manifests in this runtime are damaged" >&2
  exit 1
fi
while IFS= read -r target; do
  [[ -n "$target" ]] && install -D -m 644 "$RUNTIME_DIR/instructions/eggie.md" "$target"
done <<< "$system_instructions"
install -m 644 "$INSTALL_DIR/profile/eggie-cwd.sh" /etc/profile.d/eggie-cwd.sh
# SSH host keys that survive a reboot (see the file). Lima only, detected the
# same way as step 9b: on a cloud VM, a disk image cloned from this one must
# still get keys of its own, which is what cloud-init's default is for.
if [[ -d /mnt/lima-cidata && -d /etc/cloud/cloud.cfg.d ]]; then
    install -m 644 "$INSTALL_DIR/cloud/99-eggie-keep-ssh-host-keys.cfg" /etc/cloud/cloud.cfg.d/
fi

# 9b. WSL comes with root only: add the login account step 10 provisions,
# and keep the VM off the user's Windows files.
# A site is a cloud server whatever kernel it runs; the service made its account.
if (( SITE )); then vm=site
elif grep -qi microsoft /proc/sys/kernel/osrelease; then vm=wsl
elif [[ -d /mnt/lima-cidata ]]; then vm=lima
else vm=other
fi
if [[ "$vm" == wsl ]]; then
  bash "$INSTALL_DIR/lib/wsl-user.sh" /etc/wsl.conf /etc/sudoers.d
  # No C: drive at /mnt/c, no Windows folders on PATH; WSL reads it at boot.
  # Interop stays on: it is one kernel registration every WSL distro shares,
  # so turning it off here breaks the user's other distros.
  python3 "$INSTALL_DIR/lib/wsl-conf.py" /etc/wsl.conf \
    automount.enabled=false interop.appendWindowsPath=false
fi

# 10. per account: docker group, agent instructions, ~/projects, skills.
# A release installs the skills commit its api image names; an explicit
# EGGIE_SKILLS_SOURCE is taken as given. skills.source says which it was.
if [[ -z "${EGGIE_SKILLS_SOURCE:-}" ]]; then
  SKILLS_SOURCE="$(bash "$INSTALL_DIR/lib/skills-source.sh" "$SKILLS_SOURCE" \
    "${EGGIE_API_IMAGE:-ghcr.io/eggie-io/eggie-api:$IMAGE_VERSION}")"
fi
printf '%s\n' "$SKILLS_SOURCE" > /opt/eggie/skills.source
chmod 644 /opt/eggie/skills.source
if ! skill_agents="$(python3 "$INSTALL_DIR/lib/agents.py" --agents-dir "$RUNTIME_DIR/agents" skills)"; then
  echo "the coding-agent manifests in this runtime are damaged" >&2
  exit 1
fi
read -ra skill_agents <<< "$skill_agents"
accounts() {
  echo "root:0:0:/root"
  getent passwd | bash "$INSTALL_DIR/lib/login-users.sh" /etc/shells
}
while IFS=: read -r name uid gid home; do
  if [[ "$name" != root ]]; then
    usermod -aG docker "$name"
    # And by uid: a session open before this line keeps its old group list --
    # on Lima that is every session, multiplexed over the ssh control master
    # opened at boot. -P: a project's symlinks are not followed out of it.
    setfacl -R -P -m "u:$name:rwX" /opt/eggie/projects
    find /opt/eggie/projects /opt/eggie/transfers -type d -exec setfacl -d -m "u:$name:rwx" {} +
    setfacl -m "u:$name:r" /opt/eggie/api.token
  fi
  bash "$INSTALL_DIR/lib/install-agents.sh" "$RUNTIME_DIR" "$home" "$uid:$gid"
  bash "$INSTALL_DIR/lib/install-skills.sh" "$name" "$home" "$SKILLS_CLI" "$SKILLS_SOURCE" "${skill_agents[@]}"
done < <(accounts)

# 11. GitHub: apply on every change of the API's desired state, and once now
# so a repair or a newly added account catches up.
install -m 644 "$INSTALL_DIR/systemd/eggie-github.path" \
  "$INSTALL_DIR/systemd/eggie-github.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now eggie-github.path
if ! systemctl start eggie-github.service; then
  echo "could not apply the GitHub connection to this machine's accounts" >&2
  exit 1
fi

# 11a. site mode: sshd reads the kitchen's approved keys from /etc/ssh, the
# API writes them to /opt/eggie/ssh-keys.
if (( SITE )); then
  install -d -m 0755 /etc/ssh/eggie-keys
  install -d -m 2770 -o root -g docker /opt/eggie/ssh-keys
  install -m 644 "$INSTALL_DIR/sshd/10-eggie-keys.conf" /etc/ssh/sshd_config.d/
  # A broken sshd config would lock the owner out at the next reload.
  # sshd -t fails without this directory until sshd has run once this boot.
  mkdir -p /run/sshd
  if ! sshd -t; then
    rm -f /etc/ssh/sshd_config.d/10-eggie-keys.conf
    echo "sshd rejected the Eggie key setting; it was removed and sshd left unchanged" >&2
    exit 1
  fi
  # sshd takes the first AuthorizedKeysFile it reads, so an earlier drop-in wins over ours.
  # A here-string, not a pipe: grep -q quitting early would SIGPIPE sshd under pipefail.
  if ! grep -qi '^authorizedkeysfile .*/etc/ssh/eggie-keys/%u' <<< "$(sshd -T)"; then
    rm -f /etc/ssh/sshd_config.d/10-eggie-keys.conf
    echo "Another sshd setting overrides Eggie's AuthorizedKeysFile; it was removed and sshd left unchanged" >&2
    exit 1
  fi
  # ssh.service is inactive until the first connection (socket activation).
  systemctl try-reload-or-restart ssh.service
  install -m 644 "$INSTALL_DIR/systemd/eggie-ssh-keys.path" \
    "$INSTALL_DIR/systemd/eggie-ssh-keys.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now eggie-ssh-keys.path
  if ! systemctl start eggie-ssh-keys.service; then
    echo "could not apply the kitchen's SSH keys to sshd" >&2
    exit 1
  fi
fi

# 11b. the boot-time updater. Enabled only: starting it here would run an
# update inside this install.
install -m 644 "$INSTALL_DIR/systemd/eggie-update.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable eggie-update.service

# 11b-2. the update check and the root-side runner the API pokes by bumping
# `request`. Never started here: that would run an update inside this install.
install -d -m 2770 -o root -g docker /opt/eggie/update
chmod 2770 /opt/eggie/update
install -m 644 "$INSTALL_DIR/systemd/eggie-update-check.service" \
  "$INSTALL_DIR/systemd/eggie-update-check.timer" \
  "$INSTALL_DIR/systemd/eggie-update-now.path" \
  "$INSTALL_DIR/systemd/eggie-update-now.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now eggie-update-now.path
systemctl enable --now eggie-update-check.timer

# 11c. coding agents: the root-side runner the API pokes to detect connected
# agents and run their setup. The API writes counters here, never into a home.
install -d -m 2770 -o root -g docker /opt/eggie/agent-status /opt/eggie/agent-status/setup
chmod 2770 /opt/eggie/agent-status /opt/eggie/agent-status/setup
install -m 644 "$INSTALL_DIR/systemd/eggie-agents.path" \
  "$INSTALL_DIR/systemd/eggie-agents.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now eggie-agents.path
# Not fatal: the console only loses its "connected" line until the next poll.
# --no-block: a requested setup runs in this unit for up to 10 minutes, and the
# install would wait on it while holding update.lock.
systemctl start --no-block eggie-agents.service || echo "could not check this machine's coding agents" >&2

# 11d. stop Claude Code Desktop sessions idle for hours: Desktop keeps one
# process per session alive for 30 days. Settings live in an env file a run
# never overwrites; commented out so a new release's defaults still apply.
if [[ ! -f /opt/eggie/claude-reaper.env ]]; then
  cat > /opt/eggie/claude-reaper.env <<'EOF'
# Read by eggie-claude-reaper.service on each run; no restart needed.
# EGGIE_REAPER_IDLE_MIN=120
# EGGIE_REAPER_DRY=1
EOF
fi
install -m 644 "$INSTALL_DIR/systemd/eggie-claude-reaper.service" \
  "$INSTALL_DIR/systemd/eggie-claude-reaper.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now eggie-claude-reaper.timer

# 12. what the console's "Connect an agent" guide needs to know.
# sed, not head: head exiting early would SIGPIPE the pipeline under pipefail.
agent_user=$(getent passwd | bash "$INSTALL_DIR/lib/login-users.sh" /etc/shells | cut -d: -f1 | sed -n 1p)
printf '{"vm": "%s", "user": "%s"}\n' "$vm" "$agent_user" > /opt/eggie/connect.json
chmod 644 /opt/eggie/connect.json

# 13. marker, last: a failure above must leave no marker behind.
echo "$REF" > /opt/eggie/runtime.version
echo "Eggie runtime $REF installed"
