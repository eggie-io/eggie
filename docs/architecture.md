# Architecture

Eggie gives a non-technical user a Linux VM on their own computer that runs any
`docker-compose` project and hands back a URL for it. Users and their coding agents (Claude
Code, Codex, Cursor, Antigravity) work inside that VM. This page is the map; the `CLAUDE.md` in each folder
has the detail.

## The two halves

```
 host computer (Windows / macOS)
 ┌───────────────────────────────────────────────────────────────────────┐
 │ Eggie desktop app ──wsl.exe / limactl──→ VM: create, start, bootstrap │
 │                   ──127.0.0.1:39099────→ api   (token)                │
 │ browser / window  ──127.0.0.1:39080────→ traefik                      │
 │ coding agent      ──WSL shell / SSH────→ login account in the VM      │
 └───────────────────────────────────────────────────────────────────────┘
 eggie-vm (Ubuntu 24.04)
 ┌───────────────────────────────────────────────────────────────────────┐
 │ traefik :39080 ── /                         → web   (console)         │
 │                ── /api                      → api   (session cookie)  │
 │                ── <id>.local.eggie.space   → project containers      │
 │ api :39099 ── docker socket → project compose stacks                  │
 │            ── /opt/eggie: api.token, state.db, projects/              │
 │            ── https → Eggie service, GitHub                           │
 │ tunnel (cloudflared, only while a public URL is on) → Eggie service   │
 │ login account: shell, `eggie` CLI, coding-agent instructions, skills  │
 └───────────────────────────────────────────────────────────────────────┘
```

- **Host** (`host/`) is the desktop app: one PyInstaller-frozen binary per platform. It creates
  and starts the VM, runs one bootstrap command in it, reads the API token, talks to the
  API over HTTP, and talks to the Eggie service directly for sign-in, kitchens and agent keys. It
  holds no guest files and knows nothing about what the runtime installs.
- **Runtime** (`runtime/`) is everything inside the VM: Docker, the Traefik + API + console
  stack, the in-VM `eggie` CLI, coding-agent instructions and agent manifests. It is released
  as `runtime-vX.Y.Z` tags. The same `get.sh` would provision a cloud VM.

The two halves ship and update on their own. **A change inside the VM must never need a host
release**; if it does, the logic is on the wrong side.

## The host ↔ runtime contract

This is everything the two halves agree on. It is small on purpose:

| Item | Value | Direction |
|---|---|---|
| Bootstrap | fetch `runtime/install/get.sh` from `main` (from `dev` for the `dev` runtime), run it with `bash` | host → VM |
| Blocked network | the bootstrap exits `75` when it failed and a site it installs from does not answer | VM → host |
| Installed marker | `/opt/eggie/runtime.version` | VM → host |
| Moved by an app | `EGGIE_RUNTIME_BY_APP=1` to `get.sh`, which keeps the branch in `/opt/eggie/runtime.by-app` | both ways |
| API token | `/opt/eggie/api.token` | VM → host |
| API | port `39099`, `GET /health` returns `api` (wire-protocol number) | VM → host |
| Accepted API numbers | `/opt/eggie/host.json` (`supported_api`) | host → VM |
| Release's API number | `runtime/release.json` `api` | runtime tag → VM updater |
| Edge port | `39080` (Traefik) | VM → host |
| SSH port | `39022` (Lima) | VM → host |

Shared constants are declared on each side and kept equal by `tests/test_constants_agree.py`.
`host/` never imports `eggie_api` and vice versa (they ship as a frozen binary and a Docker image).

## Host: the desktop app

| Part | Role |
|---|---|
| `host/core/provider.py` | `VmProvider` protocol: create, start, stop, exec, forward, diagnose. `DesktopPlatform` protocol: tray, single instance, open at login |
| `host/providers/` | `Wsl2Provider` (shells `wsl.exe`) and `LimaProvider` (shells `limactl`, VM in `eggie.yaml`); `WindowsDesktop` and `MacDesktop` for what the window asks of the OS. The only place platform differences live |
| `host/core/install.py` | Setup steps: preflight → (Mac) install Lima → (Win) enable WSL, reboot gate → fetch image → create VM → (Mac) SSH alias → bootstrap → connect → verify → finish |
| `host/core/bootstrap.py` | The host's whole share of provisioning: run `get.sh` unless the marker exists |
| `host/client.py` | `ApiClient` (stdlib `urllib`), the only way the host reaches project logic |
| `host/core/cloud/` | The app's Eggie account and `CloudClient` (service calls from the host) |
| `host/desktop/` | pywebview window and tray. Signs in first, then local screens (home, setup, connect an agent), then the VM's console in the same window |
| `host/cli.py` | `eggie setup / doctor / vm / up / …`: support and packaging tool, shrinking over time |

## Runtime: inside the VM

### Provisioning

`get.sh` resolves a ref (the newest `runtime-v*` tag whose `release.json` `api` the host accepts),
downloads it into `/opt/eggie/runtime/`, and runs `install.sh`. `install.sh` installs Docker,
starts the stack, installs git/gh/Node, the in-VM `eggie` CLI, agent instructions and skills
(from the separate `eggie-skills` repo), and writes `runtime.version` **last**, so a failed install
never looks installed. Everything runs under `flock /opt/eggie/update.lock`.

### The stack (`runtime/stack.yml`)

| Service | Image | Role |
|---|---|---|
| `traefik` | Traefik | Edge on `39080`: `/` → console, `/api` → API, `Host(<id>.local.eggie.space)` → project |
| `api` | `eggie-api` (`runtime/eggie_api/`) | FastAPI on `39099`. Owns projects, jobs, sessions, accounts, GitHub, public URLs, secrets. Talks to Docker through the socket |
| `web` | `eggie-web` (`runtime/web/`) | React console served by nginx. Works offline |
| `tunnel` | cloudflared | Only under the `tunnel` compose profile, while a public URL is on |

### The API

The API keeps the logic in `domain/`, `services/` and `infra/` (no FastAPI imports) and the routes in `rest/`. Every route
is mounted twice:

- at `/` behind the bearer token, for the host and the in-VM `eggie` CLI;
- at `/api` behind an `eggie_session` cookie plus a `Host`/`Origin` allowlist, for the browser
  console. The desktop app gets the browser a session with a one-time handoff code.

State lives in `/opt/eggie/state.db` (sqlite). Slow compose work runs as in-process jobs.

### How a project runs

1. A project is a folder under `/opt/eggie/projects/` with a compose file. It gets there by
   upload, `git clone`, `eggie new`, or a coding agent creating it (the console offers to adopt
   folders the API doesn't know).
2. The API parses the compose file and detects the web service and its port (`domain/detect.py`).
3. It writes a Traefik overlay (`domain/overlay.py`) that joins that service to the `edge` network
   with a rule for `<project-id>.local.eggie.space` and `<project-id>.localhost`, then runs `docker compose up` with the
   project's file plus the overlay. The project's own files are never edited. Secrets
   reach containers as environment variables through the compose process environment and win over
   the project's own `.env`; a non-empty literal a service sets in the compose file wins over them; the
   overlay lists names only.
   File secrets (up to 64 KB) are written to `/opt/eggie/secrets/<project>/` at each start and mounted
   read-only at `/run/secrets/NAME` through the overlay's `secrets:`; the variable holds that path.
4. `*.local.eggie.space` resolves to `127.0.0.1`, so the host's browser reaches Traefik through
   the forwarded edge port. No hosts-file edits. Where the name does not resolve, the API shows
   the `.localhost` address instead (`services/local_address.py`).
5. After a VM reboot, `LifecycleService.resume_all()` restarts the projects that were running.

### Site mode

The runtime also runs on a server the Eggie service provisions. Nothing in the host changes: the
service creates the server from a snapshot, its DNS rows and its certificate, seeds the account
token through cloud-init, and runs `get.sh` with `EGGIE_SITE_HOST`/`EGGIE_SITE_DOMAIN`. Inside the
VM, `stack.site.yml` puts Traefik on 443 with the certificates in `/opt/eggie/edge`
(`services/certificates.py` keeps them current and `services/edge.py` writes Traefik's `edge.yml`), `rest/auth.py` admits the site host, and
`services/site.py` redeems web-app handoff codes with the service. A non-web service of a project
gets `<service>--<id>.<site domain>`. A console without a session sends the person to the web app's
`/kitchens/open`, which signs them in there and returns with a handoff code; the top bar's switcher
lists the account's kitchens from `GET /api/instances` and opens one through the same page (in the
system browser when the console runs in the desktop window). The console's Push sends a project to a
kitchen through `/api/transfers`. What the runtime does in site mode
is in `site-mode.md`.

### Root-side helpers

The API never writes into a user's home. When it needs root work done it writes a request file
under `/opt/eggie/`, and a systemd path unit runs a root script:

| Request | Unit | Script |
|---|---|---|
| `github/desired.json` | `eggie-github.path` | `install/lib/github-apply.sh`: configures git/gh for login accounts |
| `agent-status/check`, `setup/<id>` | `eggie-agents.path` | `install/lib/agents-run.sh`: detects connected agents, runs agent setup |

### Coding agents

Agents run as a login account in the VM. On Windows they open the VM's WSL distro; on macOS
they connect over SSH (`Host eggie` in `~/.ssh/config`). Each agent is a manifest folder in
`runtime/agents/` (where its instructions go, how to detect it, its setup command, and the guide
the console shows for a cloud kitchen; the desktop app ships its own). Agents use the in-VM `eggie` CLI to start and inspect projects, and read
`runtime/instructions/eggie.md`.

## Outside services

| Service | Used for | From |
|---|---|---|
| GitHub (`eggie-io/eggie`) | `get.sh` on `main`, `runtime-v*` tags, `app-v*` releases | VM, host |
| ghcr.io | `eggie-api` and `eggie-web` images (amd64 + arm64) | VM |
| Eggie service (`app.eggie.io`) | Sign-in, project sync, public-URL tunnels | API |
| Eggie service (`app.eggie.io`), app side | The app's own sign-in, kitchens, agent keys; needs internet, no offline mode | host |
| GitHub OAuth (Device Flow) | Connecting the user's GitHub account | API |
| Eggie service (`app.eggie.io`), events | Anonymous onboarding events, see [desktop-events.md](desktop-events.md) | host, API |

## Updates

- **Runtime.** At every VM boot, `eggie-update.service` runs `get.sh` in update mode. It moves to the
  newest tag whose `api` is in `host.json`, pulls images before touching anything, and rolls back
  if `install.sh` fails. A host that sees an API it can't speak triggers the update at once.
  A running VM also checks every 6 h (`eggie-update-check.timer`, writes `/opt/eggie/update/available.json`);
  the console offers **Update now**, which bumps `/opt/eggie/update/request` and `eggie-update-now.path` runs the same flow.
- **Desktop app.** On launch it checks `app-vX.Y.Z` GitHub releases and offers **Update**.
- **Before a release.** Work lands on `dev`, not `main`. Test VMs follow the `dev` images (the dev
  channel) the same way, by build instead of by tag, and the app is tried as a signed release
  candidate, `app-vX.Y.Z-rc.N`, that only candidates and test machines are offered. A runtime
  release also freezes the `eggie-skills` commit it installs. See [releasing.md](releasing.md).
- **Two version numbers.** The release number lives only in the tag. `API_VERSION` is the
  wire protocol; bump it only for an incompatible change to a route the host calls, and ship a
  host that accepts it first. See [releasing.md](releasing.md).

## Platforms

| | Windows | macOS |
|---|---|---|
| VM | WSL2 distro `eggie-vm`, imported from an Ubuntu 24.04 rootfs | Lima VM `eggie-vm` (`host/providers/eggie.yaml`) |
| Port forwarding | WSL `localhostForwarding` | Lima `portForwards`, loopback |
| Agent access | WSL distro (Codex opens `\\wsl.localhost\eggie-vm\opt\eggie\projects`) | SSH on `39022` |
| Status | Primary, tested | Mostly unverified |

## Trust boundary

The VM is the boundary. Everything inside it (the Docker socket, every project container, every
login account, every agent) is root-equivalent. All host forwards are loopback-only. A public URL
is the one way in from outside the machine. The API token tells the host apart from a stray
container; it is not authentication. Secrets live in `state.db`, readable by anything root-equivalent in the VM,
coding agents included: they protect against leaks into files, git and chat, not against the
agent. Details: [security.md](security.md).

## Where things live

```
host/              desktop app: providers, setup, ApiClient, desktop window
packaging/         Windows installer, macOS pkg, image build script
runtime/install/   get.sh, install.sh, boot updater, root helpers, systemd units
runtime/stack.yml  the compose stack inside the VM
runtime/stack.site.yml  the override for a site: Traefik on 443 with TLS from /opt/eggie/edge
runtime/install/snapshot-prep.sh  strips per-instance state before a server is imaged
runtime/eggie_api/services/site.py  site sign-in: redeems web-app handoff codes with the service
runtime/eggie_api/services/certificates.py  fetches and renews the site's certificates
runtime/eggie_api/ the API
runtime/web/       the browser console
runtime/cli/       the in-VM `eggie` command
runtime/agents/    one manifest per coding agent
runtime/instructions/  what coding agents read
tests/             all Python tests, mirroring host/ and runtime/
```
