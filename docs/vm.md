# The VM

The guest is always Ubuntu 24.04 running Docker. It's named `eggie-vm` on both platforms.

| | Windows | macOS |
|---|---|---|
| Backend | WSL2 distro | Lima (`vz`) |
| Host-side data | `%LOCALAPPDATA%\Eggie\` (`vm\`, `cache\`) | `~/.local/share/eggie/` (`vm/`, `cache/`, `lima/`) and `~/.lima/eggie-vm/` |
| Shell as root | `wsl -d eggie-vm -u root --cd ~` | `limactl shell eggie-vm -- sudo -i` |

On Windows, always pass `-d eggie-vm`. Every WSL distro reports the Windows machine name as its
hostname, so the prompt doesn't tell you which one you're in. On macOS, `sudo` in the VM needs no
password, and `limactl list` shows the VM's status and ports. **Nothing from the Mac is mounted**
(`mounts: []`): projects reach the VM over HTTP uploads, not a shared folder.

An interactive login shell that starts in `$HOME` moves to `~/projects` (`/etc/profile.d/eggie-cwd.sh`,
installed by the runtime). On Windows add `--cd ~` — without it `wsl` opens in the current Windows folder
and stays there.

## Creating it by hand

`eggie setup` is the normal path. To use the lower-level commands on Windows, first point
`EGGIE_ROOTFS` at Canonical's Ubuntu 24.04 WSL image, using a **Windows** path because it goes
straight to `wsl --import`:

- amd64: <https://releases.ubuntu.com/24.04.4/ubuntu-24.04.4-wsl-amd64.wsl>
  (sha256 `9b2f7730dc68227dd04a9f3e5eab86ad85caf556b8606ad94f1f29ff5c4fd3f5`)
- arm64: <https://cdimages.ubuntu.com/releases/24.04.4/release/ubuntu-24.04.4-wsl-arm64.wsl>

```powershell
$env:EGGIE_ROOTFS = "C:\Users\you\Downloads\ubuntu-24.04.4-wsl-amd64.wsl"
eggie vm create      # import, enable systemd, install the runtime
eggie vm start | vm stop | vm destroy
eggie port add <guest> <host> | port remove <guest> <host> | port list
```

`vm create` writes `/etc/wsl.conf` with just `[boot] systemd=true`. It does this only right after a
successful import, so it never overwrites what the runtime wrote. The runtime install owns the rest
and enforces it on every install, update and repair:

```ini
[boot]
systemd=true

[user]
default=eggie

[automount]
enabled=false

[interop]
appendWindowsPath=false
```

- `[user]`: `wsl -d eggie-vm` opens as `eggie` (passwordless `sudo`), not root. An existing
  `[user]` section is left alone.
- `[automount]` and `[interop]`: no Windows drives under `/mnt`, no Windows folders on `PATH`
  (see `security.md`). These are rewritten every run. Interop itself stays on: turning it off
  breaks it in the user's other WSL distros.

WSL reads the file only when the distro starts. Setup restarts a VM it has just created once,
right after the first install. An existing VM picks up a change at its next start (Windows
restart, `wsl --shutdown`, or `eggie vm stop` then `start`); nothing restarts a running VM for it.
Until then `ls /mnt/c` still lists the drive.

With no Windows folders on `PATH`, nothing in the VM can open a Windows browser. A tool that wants to (a CLI's
`login`, for example) prints the link instead: copy it into a browser on Windows.

## Where things are inside

| Path | What |
|---|---|
| `/opt/eggie/runtime.version` | Installed runtime tag. If this file is missing, the runtime isn't installed |
| `/opt/eggie/runtime.by-app` | Only on a test VM: the branch a release candidate of the app moved it to |
| `/opt/eggie/runtime/` | The unpacked `runtime/` tree of that tag |
| `/opt/eggie/stack.yml` | Traefik + API + web compose stack |
| `/opt/eggie/api.token` | Shared secret between the host and the API |
| `/opt/eggie/state.db` | Project state (sqlite) |
| `/opt/eggie/projects/<id>/` | Each project; the generated Traefik overlay is at `.eggie/overlay.yml` |
| `/opt/eggie/secrets/<project>/` | File secrets of the project, rewritten at each start |
| `/opt/eggie/uploads/` | Partially uploaded files |
| `/opt/eggie/tunnel/token` | Public-URL tunnel token; present only while a public URL is on |
| `/opt/eggie/connect.json` | VM kind and login user, shown by the console's agent guide |

```bash
docker ps                                                   # traefik, api, web, projects
docker compose -f /opt/eggie/stack.yml logs -f api
curl -s 127.0.0.1:39099/health
bash /opt/eggie/runtime/install/install.sh "$(cat /opt/eggie/runtime.version)" --repair  # re-run the install, output shown live
```

Ports: the API listens on `39099`, and all project and console traffic enters through Traefik on
`39080`. Project URLs look like `http://<name>.local.eggie.space:39080`.

Every project also answers at `http://<name>.localhost:39080`, which needs no DNS. Eggie shows that
address instead when the usual name does not resolve (some routers, VPNs and DNS filters refuse names
that point to this computer, and offline none resolve), and goes back by itself. The desktop app's
Settings can make it permanent. Safari opens `.localhost` names from macOS 26.

## Connect Claude Code and Codex

```bash
eggie login                      # sign in to your Eggie account in the browser
eggie kitchens                   # your kitchens: name, status, owner, title
eggie connect                    # both agents, every kitchen you own, and this computer's VM
eggie connect --kitchen shop     # one kitchen (repeatable); --local for the VM only
eggie connect codex              # one agent: claude, codex, cursor or antigravity
eggie connect --remove [...]     # undo, same selectors
```

`eggie setup --headless` sets this computer's VM up from the terminal, the same steps as the
window's "Set up on this computer". Exit code 2 means Windows must restart first (the Eggie
window continues by itself after it), 3 that a setup is already running.

`eggie login` and the Eggie app share one sign-in (`account.json`), so either one signs in both.
It prints the sign-in link, opens it, and waits up to 10 minutes for the page to be finished.
Kitchens need it; the VM on this computer does not.

`cursor` and `antigravity` set up access only (the ssh host), which is all those two need. With one agent and one
place (`eggie connect claude --local`) the command ends with the clicks left in the agent's own
app. That is the form `https://eggie.io/agent-ready.md` tells a coding agent to run when a person
asks it to install Eggie.

For a kitchen it makes this computer's key (`~/.eggie/ssh/eggie_ed25519`, never `~/.ssh`), opens
the web app to approve it, then writes a `Host eggie-<name>` block in `~/.ssh/config`, an
`Eggie · <kitchen>` entry in `~/.claude/settings.json` and a connection in
`~/.codex/codex-app/config.json` (`$CODEX_HOME` when set). Codex is installed on the kitchen if
missing and signed in through this computer's browser (port 1455 must be free). On a Mac the VM
gets the same through `Host eggie`; on Windows only Codex needs a step (Eggie installs and signs in
Codex inside the VM, then marks the projects folder trusted in Codex's `config.toml`). Quit and reopen both apps afterwards. `--remove` also asks the service to drop this
computer's key; a Codex connection already imported stays in Codex Settings → Connections until
removed there.

## Idle Claude Code sessions

Claude Code Desktop, connected over SSH, keeps one `claude` process per session alive (so a task
survives the laptop sleeping) and stops it only after 30 days without a connection. At 60–300 MB
each, a day of new sessions fills the VM's memory. `eggie-claude-reaper.timer` runs
`install/lib/claude-reaper.sh` 30 minutes after boot and every 30 minutes after that, on local
VMs and sites alike. It sends `SIGTERM` to a process whose binary is
`~/.claude/remote/ccd-cli/<version>` when that session's transcript,
`~/.claude/projects/*/<session id>.jsonl`, has not changed for 2 hours. The transcript stays;
the next message from Desktop starts a fresh process on the same session.

It goes by the transcript, not CPU: an idle session still uses 9–39 s of CPU per 30 minutes, so
CPU can't tell idle from busy. The transcript is appended on every message and agent step.

Settings, in `/opt/eggie/claude-reaper.env` (read on every run; an install never overwrites it):

| Variable | Default | |
|---|---|---|
| `EGGIE_REAPER_IDLE_MIN` | `120` | Minutes without a transcript change before the process is stopped |
| `EGGIE_REAPER_DRY` | `0` | `1` logs what would be stopped and stops nothing |

```bash
systemctl list-timers eggie-claude-reaper.timer
journalctl -t eggie-reaper        # one line per ccd-cli process with its idle_min; "reap ..." when stopped
```

Accepted trade-offs: a session that waits more than 2 hours on a permission prompt is stopped, and
the user sends the message again; a `/loop` with an interval over 2 hours is stopped between runs.

## Site mode (a server)

The same runtime on a server the Eggie service provisions. `get.sh` with `EGGIE_SITE_HOST` (the
console, e.g. `foo.eggie.io`) and `EGGIE_SITE_DOMAIN` (projects, e.g. `foo.eggie.space`) writes
`/opt/eggie/site.env`; every later run reads it. Differences from a local VM:

| | Local VM | Site |
|---|---|---|
| Edge | `http://localhost:39080` | `https://<site host>` (80 redirects) |
| Project URL | `http://<id>.local.eggie.space:39080` | `https://<id>.<site domain>` (`https://<service>--<id>.<site domain>` for a non-web service) |
| Compose | `stack.yml` | `stack.yml` + `runtime/stack.site.yml` |
| Certificate | none | the pairs in `/opt/eggie/edge/certs/<id>/`, fetched from the service daily |
| Sign-in | desktop handoff | handoff from the web app, redeemed with the service |
| Account | device-code sign-in | seeded from `/opt/eggie/account.json` at first boot |
| Public URLs | optional | not available (everything already is) |

Build a snapshot: install with no site variables, run `bash /opt/eggie/runtime/install/snapshot-prep.sh`
(it also drops root's key and shell history and resets the machine id), image. First boot of a server from it: cloud-init writes `account.json`, creates the login user,
and runs `get.sh` with `EGGIE_RUNTIME_REPAIR=1` plus the two site names.

On a site server the memory limits for login accounts, the swap size and swappiness, the disabled
dynamic motd and the sshd hardening come from the service's snapshot, not from the
runtime; leave them as they are.

## Troubleshooting

- **WSL says the VM is running but nothing answers.** WSL's service can hang, often after sleep,
  with `Wsl/Service/CreateInstance/0x8007274c`, while `wsl -l --running` still lists `eggie-vm`.
  Try `wsl --terminate eggie-vm` first. `wsl --shutdown` always clears it, but it also stops
  every other distro and Docker Desktop.
- **The install failed partway.** `runtime.version` is written last, so a failed install never
  looks installed. Re-run setup, or run `install.sh ... --repair` in the VM (above) to see the
  output live.
- **`eggie doctor`** lists what the host is missing and exits non-zero if the host is
  unsupported.

## Uninstalling

```bash
eggie uninstall --purge                 # destroys the VM, every project in it, and the cache
bash packaging/macos/uninstall.sh        # macOS, installed from the .pkg: also removes the app (run as yourself, not sudo)
```

On Windows, the uninstaller in Apps & Features runs `eggie uninstall --purge` itself.
