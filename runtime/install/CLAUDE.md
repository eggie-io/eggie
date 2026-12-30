# runtime/install/ — provisioning scripts

Run as root inside the VM (WSL, Lima, or a cloud VM). Tests: `tests/runtime/test_get_sh.py`,
`test_install_shell.py`, `test_swap.py`, `test_install_agents.py`, `test_install_skills.py`, `test_agents_manifests.py`, `test_login_users.py`, `test_wsl_user.py`, `test_github_apply.py`, `test_agents_run.py`,
`tests/runtime/test_boot_update.py`, `test_image_version.py`, `test_branch_images.py`, `test_skills_source.py`, `test_metadata_guard.py`, `test_snapshot_prep.py`, `test_claude_reaper.py`.

## `get.sh` is a live contract for every shipped host

Hosts fetch it from **`main`**, not from a tag, so an edit here reaches every installed host at once.
That is why work lands on `dev` first: a VM on the dev channel installs and updates with `dev`'s
copy, so a change is tried there before `main` serves it. `boot-update.sh` does the swap from
`main` to the branch, because a repair from the desktop app names `main`'s URL whatever is installed.
Keep backward compatible: its env vars (`EGGIE_RUNTIME_REPO`, `EGGIE_RUNTIME_REF`,
`EGGIE_RUNTIME_REPAIR`, `EGGIE_RUNTIME_API`, `EGGIE_RUNTIME_UPDATE`, `EGGIE_RUNTIME_BY_APP`, `EGGIE_RUNTIME_FROM`, `EGGIE_SITE_HOST`/`EGGIE_SITE_DOMAIN` (site mode, both or neither,
persisted to `/opt/eggie/site.env`), `EGGIE_CLOUD_URL`/`EGGIE_WEB_URL` (site mode only, the creating service's
addresses, https, persisted to `site.env`)), the marker path
`/opt/eggie/runtime.version`, and its exit semantics.

Flow: `resolve_ref` (explicit `EGGIE_RUNTIME_REF` → installed ref on repair → highest `runtime-v*`
tag by `sort -V`, filtered to `EGGIE_RUNTIME_API` when set — the newest tag whose
`runtime/release.json` declares an accepted `api`) → download that ref's tarball → replace
`/opt/eggie/runtime/` with its `runtime/` → run `install/install.sh <ref> [--repair]`. Every
install also writes `/opt/eggie/runtime.env` (`EGGIE_RUNTIME_URL`, `EGGIE_RUNTIME_REPO`), the
source a later update reads; an update writes it only once it succeeded.
`EGGIE_RUNTIME_BY_APP=1` with a branch leaves its name in `/opt/eggie/runtime.by-app`: a release
candidate of the desktop app moved this VM, so the public app may move it back. It is not written on
a VM already on that branch. A release install
removes the file, and so does a person naming the ref themselves (no update mode). The whole flow — install, repair and update alike — runs under
`flock /opt/eggie/update.lock`, so a host-started update and the boot unit can't interleave.

Any failure ends in `on_exit`, which asks the sites an install downloads from (`unreachable_sites`)
and, when one does not answer, names it on the last stderr line and exits 75; otherwise the failing
command's own code stands. It never runs before or during an install that works. A new download
source in `install.sh` or `stack.yml` belongs in that list.

### Update mode (`EGGIE_RUNTIME_UPDATE=1`)

A no-op when the resolved ref is already installed, or sorts below an installed `runtime-v*` tag
(a failed `release.json` fetch must never cause a downgrade). One exception: an explicit
`EGGIE_RUNTIME_REF` naming the installed **branch** installs it again, because a branch moves
under its name (`boot-update.sh` asks for this once the branch's images changed). A branch with
images of its own is installed, in every mode, at the commit they were built from, not its head.
`EGGIE_RUNTIME_FROM` is the ref `boot-update.sh` decided from, before it had the lock: if something else
is installed by then, an app moved the VM and the update stops.
An update to a named ref is refused when the tree's `release.json` speaks an API outside
`EGGIE_RUNTIME_API`. Otherwise: stage the new tree and
`docker compose ... pull` its images before touching anything installed (with `EGGIE_VERSION`
set to the new release's, since `.env` still names the installed one); on success, move
`/opt/eggie/runtime` to `/opt/eggie/runtime.prev` and swap the new tree in; if `install.sh`
then fails, restore `runtime.prev` and re-run its `install.sh` to roll back, exiting with the new
`install.sh`'s code. The swap records the previous ref in
`runtime.prev.version`; a successful update deletes both. Every run starts by repairing what an
interrupted one left: `runtime.prev` with no marker (killed while the new `install.sh` ran) is
moved back and its `install.sh` re-run with the recorded ref; `runtime.prev` without `runtime` (a
crash between the two moves) is moved back. `boot-update.sh` reads `runtime.prev.version` when
the marker is missing, so the next boot does this and then updates again.

### `lib/boot-update.sh` + `systemd/eggie-update.service`

The unit `install.sh` installs and **enables but never starts** — it only ever runs at the
VM's own boot. It is `Type=exec`, not oneshot, so boot never waits for the update, and it has no
`Wants=network-online.target` (that pulls in `systemd-networkd-wait-online`, which stalls under WSL). A VM installed from a ref that isn't a `runtime-vN.N.N` tag (a pinned
branch) is never moved to a release; it is reinstalled from its own branch when
`lib/branch-images.sh check` says `changed` (below), or without asking when the marker is missing. For a release it reads the accepted API from `/opt/eggie/host.json` (falling back to the installed
release's own `api` when the host never wrote one), retries fetching `get.sh` a few times in case
the network comes up after the unit starts, then runs it with `EGGIE_RUNTIME_UPDATE=1`.

### `lib/branch-images.sh`: the dev channel

`build <ref>` prints what ghcr holds under the branch's name: `<ref> <commit> <api digest> <web
digest>`. The commit is an annotation on the image index (`build.sh --revision`), not a label:
`eggie-web` inherits a `revision` label from its nginx base. `get.sh` writes that line to
`/opt/eggie/runtime.build` only after `install.sh` succeeded, and removes the file for a release.
`check <ref>` compares ghcr with that file: `changed`, `same`, `pushing` (CI has pushed only one of
the pair: no update, and the last offer is kept), nothing when the VM does not run the branch's own images, non-zero when ghcr could not
say. Never compare with docker's local images instead: an update pulls them before it installs, so
a failed one would read as current. `boot-update.sh` reinstalls on `changed`; `update-check.sh`
writes the branch's own name to `available.json`, which the API shows as `<branch> (newer build)`.

### `lib/metadata-guard.sh` + `systemd/eggie-metadata-guard.service`

Site mode only (step 7b): a oneshot unit ordered before `docker.service` that adds an idempotent
`DROP` for `169.254.169.254` to the `DOCKER-USER` chain, so containers cannot read the droplet's
user data (which seeded `account.json`).

### `lib/claude-reaper.sh` + `systemd/eggie-claude-reaper.{service,timer}`

Every install, both modes (step 11d): every 30 minutes, `SIGTERM` to Claude Code Desktop processes
(`~/.claude/remote/ccd-cli/*`) whose `--session-id`/`--resume` transcript under
`~/.claude/projects/*/` is older than `EGGIE_REAPER_IDLE_MIN`. Settings in
`/opt/eggie/claude-reaper.env`, written commented-out only when absent. It depends on Desktop's
binary path, cmdline and transcript layout, which any Desktop release may change: it then
stops nothing (a new binary path even silently), and the fix ships as a runtime release. Never kill on anything but a
matched transcript (`docs/security.md`).

## `install.sh` — numbered steps, order matters

a 4 GiB `/swapfile` when the VM has no swap (`lib/swap.sh`; Lima and cloud images ship none, WSL
has its own; not fatal; existing swap or `/swapfile` of any size is never touched — a droplet's 1 GB one comes from the snapshot) → Docker (from Docker's repo, guarded on the package) → `acl` and `libnss-myhostname` (so Python and Node, not only curl, open `<name>.localhost`) → `edge` network → `/opt/eggie` permissions →
docker GID and the image version (`lib/image-version.sh`: a `runtime-vX.Y.Z` ref runs `X.Y.Z`;
any other ref runs `EGGIE_IMAGE_VERSION` when set, else the images ghcr holds under the ref's own
name when both `eggie-api` and `eggie-web` have one — so `EGGIE_RUNTIME_REF=dev` runs the `dev`
images the **Dev runtime** workflow pushed — else the newest release's; a private package reads as
absent, and ghcr not answering at all is a failure, not a silent release) into `.env` for `stack.yml` → token (only if absent) → the compose stack
(always pulls, except under `EGGIE_SKIP_PULL=1`, which only `scripts/dev.sh --full` sets after building the images in the VM; recreates the api on a new token or repair) → git, gh, bubblewrap (Codex's command sandbox) and, where the kernel has the switch, `/etc/sysctl.d/60-eggie-userns.conf` allowing unprivileged user namespaces (Ubuntu 24.04 blocks bwrap otherwise; see `docs/security.md`) → Node ≥ 24 from NodeSource →
`/usr/local/bin/eggie` (built from `cli/eggie_cli/` with `zipapp`) → the system-wide instruction files the agent manifests name (`lib/agents.py instructions --system`) → `/etc/profile.d/eggie-cwd.sh` (interactive login shells in `$HOME` open in `~/projects`) → on WSL only, `lib/wsl-user.sh`: the `eggie` account (uid ≥ 1001, passwordless sudo) and `[user] default=eggie` in `/etc/wsl.conf`, so Claude Code is not run as root; then `lib/wsl-conf.py` enforces `[automount] enabled=false` and `[interop] appendWindowsPath=false` (no Windows drives, no Windows `PATH`), rewriting those keys every run and leaving every other line alone → per account (root + `lib/login-users.sh`):
each manifest's per-account instruction block and the `~/projects` link (`lib/install-agents.sh`) and
`npx -y skills@1.5.26 add $SKILLS_SOURCE -s '*' -g -a $(agents.py skills) -y </dev/null`
via `lib/install-skills.sh`, which retries up to three times, removing that user's `~/.npm/_npx`
in between (a failed download leaves a half-installed package there that npx reuses as is;
`npm cache clean` does not help;
`SKILLS_SOURCE` is `eggie-io/eggie-skills`, plus `#<commit>` when the api image carries the label
`io.eggie.skills` (`lib/skills-source.sh`: a release's frozen skills; a branch's images and local
builds have no label and install the newest); the source used is written to `/opt/eggie/skills.source`;
`EGGIE_SKILLS_SOURCE` overrides and is taken as given) → the VM kind (`wsl`/`lima`/`other`) and first login user into
`/opt/eggie/connect.json` (read by `GET /connect`) → **`runtime.version` last**, so a failed
install never looks installed. Re-running is safe; the comments in the script explain each guard —
read them before reordering.

`lib/github-apply.sh` runs as root from the `systemd/eggie-github.path` unit when the API writes
`/opt/eggie/github/desired.json` (see `runtime/eggie_api/CLAUDE.md`).

`lib/agents-run.sh` runs as root from `systemd/eggie-agents.path` whenever the API writes
`/opt/eggie/agent-status/check`: `lib/agents.py run` marks each agent in the manifests
(`runtime/agents/`) connected or not and runs `setup.run` for every `setup/<id>` request number
above the one it last handled, into `status.json`. systemd drops triggers that arrive during a pass,
so the runner re-reads `check` and passes again (at most 5); a 10-minute setup holds detection up
meanwhile.

`lib/update-check.sh` + `lib/update-now.sh` (step 11b-2) work in `/opt/eggie/update/` (`2770 root:docker`).
`eggie-update-check.timer` (10 min after boot, then every 6 h) runs the check: `resolve_ref` from
`get.sh` with the host's accepted API, written to `available.json` only when the result sorts strictly
above the installed tag. A branch is never offered a release and git is not called: it is offered
its own name when `branch-images.sh check` says `changed`, else `null`. Any failure exits non-zero
and keeps the last answer. `eggie-update-now.path` fires when the API bumps `request`;
`update-now.sh` runs `boot-update.sh` if `request` is above `status.json`'s, records
`running`/`done`/`failed` (with the last stderr line), then re-runs the check. Never `start`
`eggie-update-now.service` from `install.sh`. `snapshot-prep.sh` strips the directory.

## Site mode

`get.sh` writes `/opt/eggie/site.env` from `EGGIE_SITE_HOST`/`EGGIE_SITE_DOMAIN` (both or neither,
bare lowercase hostnames), plus `EGGIE_CLOUD_URL`/`EGGIE_WEB_URL` when given (a non-production
service); a run without the site names keeps the file. `install.sh` sources it: appends
`EGGIE_SITE_HOST`, `EGGIE_DOMAIN`, `EGGIE_API_BIND=127.0.0.1`, `EGGIE_EDGE_BIND=127.0.0.1` and the
service URLs (when set; `stack.yml` passes them to the api, empty means production) to `.env`, adds
`-f $RUNTIME_DIR/stack.site.yml` (`$SITE_STACK`, unquoted on purpose) to the stack's compose
commands, creates `/opt/eggie/edge` (`2770 root:docker`: the API writes `edge.yml` and the certificates, Traefik
reads), enables the metadata guard unit (step 7b) and records `"vm": "site"`. `snapshot-prep.sh` strips per-instance state before a server is
imaged (`tests/runtime/test_snapshot_prep.py`).

## Testing

`bash -n` plus text assertions over `install.sh`; `resolve_ref` sourced from `get.sh` with a fake
`git` on `PATH`; `install-agents.sh`/`login-users.sh` run against temporary homes;
`install-skills.sh` against a fake `runuser` on `PATH`; `update-check.sh` with fake `git`/`curl` and
`update-now.sh` with fake sibling scripts in a temp `lib/` (`tests/runtime/test_update_*.py`). Nothing touches
the network. apt, NodeSource and npm are covered by CI's `runtime` job
(`scripts/ci/runtime_acceptance.py`): it installs this checkout on a GitHub Ubuntu 24.04 runner
through the host's own `bootstrap()`, as root from `/root` like WSL, with an `eggie` account made by
`wsl-user.sh`, then runs setup's connect and verify, checks every account, repairs and checks again.
It uses images built from the checkout, so ghcr pulls, WSL, Lima and the Docker install itself
(the runner already has docker-ce) are still covered only by the live-VM acceptance run.

## Things that will bite you

Only what no test or script comment already holds; the permission, ACL and WSL guards are
explained where they run.

- uid 1000 is the API container's (`runtime/eggie_api/Dockerfile`), so no login account may take
  it: WSL2's `eggie` is created from 1001 up (`lib/wsl-user.sh`).
- While the console's agents screen is open, journald shows an `eggie-agents.service`
  Started/Finished pair every 3 s: each status poll triggers a detection pass.
- The kitchen's SSH keys are copied from `/opt/eggie/ssh-keys` to `/etc/ssh/eggie-keys/<login>`
  by `lib/ssh-keys-apply.sh`: `/opt/eggie` is group-writable, so sshd's StrictModes would refuse
  a keys file there. Site mode only.
