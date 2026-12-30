# Development

## Python (host + API)

Needs Python **3.12+**. On macOS, `python3` may be an older version; use the venv.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"    # host deps + pytest + PyInstaller
```

The API's dependencies aren't part of `.[dev]`, which covers only the host. They're declared in
`runtime/eggie_api/pyproject.toml`. The API tests also need `httpx`, because FastAPI's
`TestClient` uses it:

```bash
.venv/bin/python -m pip install "fastapi>=0.110" "uvicorn[standard]>=0.30" pyyaml httpx
```

```bash
.venv/bin/python -m pytest -q                                   # everything, under a minute
.venv/bin/python -m pytest tests/runtime/api/test_project.py -q # one file
.venv/bin/python -m pytest -k classify -q                       # by name
```

Tests never start a VM or use the network. Providers get a fake runner, and the runtime shell
scripts run under `bash` with fake tools on `PATH`.

CI (`.github/workflows/ci.yml`) runs these suites and the web tests on every PR and push to
`dev` and `main`. Its `runtime` job also installs the PR's runtime for real on a throwaway Ubuntu 24.04
runner, the way the host does in a new VM, and runs setup's checks against it
(`scripts/ci/runtime_acceptance.py`). Don't run that script on your own machine: it installs
Docker units, systemd units and an `eggie` account system-wide.

### Known failures on a macOS dev machine

The suite targets Linux/WSL and Python 3.12. On macOS with Python 3.13, 11 tests fail, and none
of them point at a product bug:

| Tests | Why |
|---|---|
| `tests/runtime/test_install_agents.py`, `test_get_sh.py` | The guest scripts are written for GNU `sed`/`tar`; macOS ships BSD versions |
| `tests/runtime/test_github_apply.py` | `${1,,}` needs bash 4+; macOS `/bin/bash` is 3.2 |
| `tests/runtime/api/test_health.py` (one case) | Python 3.13 formats IPv4-mapped addresses differently from 3.12 |
| `test_api_auth.py`, `test_api_browser_auth.py` (route sweeps) | They find fewer routes under the installed FastAPI version |

Run the suite on Linux/WSL before trusting a red result from a Mac.

In the WSL sandbox, `/tmp/pytest-of-$USER` can be owned by root, which breaks `tmp_path`. Run with
`TMPDIR=<a writable dir>`.

### Running the host from a checkout

```bash
eggie doctor
eggie setup              # opens the desktop window
eggie setup --headless   # terminal only
python -m host.desktop    # the window on its own
```

On Windows, run these from Windows (PowerShell), not from a WSL shell. The host drives `wsl.exe`,
and from inside WSL it fails with `unsupported host platform: linux`. `setup.ps1` does a full dev
install: it finds a Python, builds `.venv`, downloads the Ubuntu rootfs into
`%LOCALAPPDATA%\Eggie\cache`, creates the VM and drops an `eggie.cmd` shim in the repo. Flags:
`-Rootfs <path>` reuses a rootfs you already have; `-NoCreate` skips creating the VM.

### Host + runtime from your checkout together

`scripts/dev.sh` (macOS) and `scripts\dev.cmd` (Windows) run this working tree's runtime in the VM
and its host window against it, with nothing pushed. They copy `runtime/` into the VM, build
`eggie-api` and `eggie-web` there (tag `local`, Docker's cache makes an unchanged rebuild take
seconds), restart them, rebuild the in-VM `eggie` CLI and open `python -m host.desktop`. Re-run
after each change.

```bash
scripts/dev.sh                # fast loop
scripts/dev.sh --full         # the whole install.sh too (agents, skills, systemd units); creates the VM if missing
scripts/dev.sh --only web     # rebuild one image
scripts/dev.sh --no-window    # update the VM only
scripts/dev.sh --release      # back to the latest released runtime
```

On Windows, run it from PowerShell (not WSL) after `.\setup.ps1 -NoCreate` has built `.venv`.
`dev.cmd` starts `dev-windows.ps1` past the execution policy, which blocks `.ps1` files by
default. The flags are `-Full`, `-Only web`, `-NoWindow` and `-Release`. The checkout can live on a
Windows drive or inside a WSL distro (`\\wsl.localhost\...`).

```powershell
.\scripts\dev                # fast loop
.\scripts\dev -Only web      # rebuild one image
```

The VM then reports runtime `local`. Neither the host's bootstrap nor the boot updater replaces a
non-release runtime, so it stays until `--release`. Quit the installed Eggie app first: both
windows drive the same VM, and its Quit stops it. On Windows the dev window would only bring the
installed one forward, so the script refuses to run while it is open. `--full` runs `install.sh`
with `EGGIE_SKIP_PULL=1`, which skips the ghcr pull for the images built in the VM.

To install a runtime other than the latest release, set `EGGIE_RUNTIME_REF=<branch|tag>`. A branch
runs the images pushed under its name (`packaging/images/build.sh --push --tag <branch>`) when ghcr
has both, the newest release's otherwise; `EGGIE_IMAGE_VERSION=<tag>` overrides either. To
fetch the installer from somewhere else, set `EGGIE_RUNTIME_URL`. Do not push images as `dev` by
hand: that tag is the dev channel and every VM on it would follow.

### The dev channel

What is merged into `dev` can be run on a test VM without a release. The **Dev runtime** workflow
pushes `eggie-api:dev` and `eggie-web:dev` after every merge that touches the runtime. A VM
installed from the branch `dev` runs those images, the install scripts from `dev` and the newest
skills.

To test a release candidate of the app you need none of the commands below: one built from `dev`
[brings the `dev` runtime](releasing.md#which-runtime-an-app-brings) and the public release takes
the VM back. So does the window run from source: it counts as a public app. The commands are for
running `dev` with a public app or on a cloud VM, and a VM put on the channel by them stays there
until you take it off.

Put an existing VM on the channel (Windows, then macOS; on a cloud VM run the part in quotes as
root):

```powershell
wsl -d eggie-vm -u root -- bash -lc "curl -fsSL https://raw.githubusercontent.com/eggie-io/eggie/dev/runtime/install/get.sh | EGGIE_RUNTIME_REF=dev bash"
```

```bash
limactl shell eggie-vm -- sudo bash -lc "curl -fsSL https://raw.githubusercontent.com/eggie-io/eggie/dev/runtime/install/get.sh | EGGIE_RUNTIME_REF=dev bash"
```

From then on it keeps itself current. At every start, and every 6 hours while it runs, it asks
ghcr whether the `dev` images changed (`runtime/install/lib/branch-images.sh`). A start updates
at once; a running VM shows **Update available** in the console, and **Update now** installs the
build. The update panel says `dev` with the commit it was built from, the desktop app's footer
`dev`. The images name their commit and the VM installs that commit's scripts with them, not the
head of `dev`, so a merge shows up some minutes later, when the workflow has finished. An update
that failed or was cut short is tried again at the next start; until then a failed one leaves the
old scripts with the new images. A build with a new API number is refused, and the console says so:
update the desktop app first, or on a cloud VM run the install command again.

Take it off the channel, back to the latest release, with the same command without the ref and
from `main` (a candidate built from `dev` puts it back at its next launch):

```powershell
wsl -d eggie-vm -u root -- bash -lc "curl -fsSL https://raw.githubusercontent.com/eggie-io/eggie/main/runtime/install/get.sh | bash"
```

To set up a new machine straight onto the channel, set `EGGIE_RUNTIME_REF=dev` and
`EGGIE_RUNTIME_URL=https://raw.githubusercontent.com/eggie-io/eggie/dev/runtime/install/get.sh`
in the environment before the app's first setup.

The desktop app has its own test builds, the release candidates: see
[releasing.md](releasing.md#the-flow-dev-test-publish). `EGGIE_APP_CANDIDATES=1` in a test
machine's environment makes a public app there offer them.

To run against a service other than production (staging), pass `--service <url>` (`-Service <url>`
on Windows), the service's web app address; its API is `<url>/api`. It writes `EGGIE_CLOUD_URL`
and `EGGIE_WEB_URL` into the VM's `/opt/eggie/.env`, and starts the window with
`EGGIE_WEB_APP_URL`, `EGGIE_SERVICE_API_URL` and `EGGIE_EVENTS_URL` pointing at it. The fast
loop keeps it; `--full` and `--release` go back to production unless you pass it again, and
`--service prod` goes back explicitly.

A run from source sends no [desktop events](desktop-events.md). To test them, set
`EGGIE_EVENTS_URL=<base>` (events go to `<base>/v1/desktop-events`).

## Web console (`runtime/web/`)

Needs Node **24+**.

```bash
cd runtime/web
npm install
npm run dev              # Vite + an in-browser mock API
npm test                 # Vitest
npm run typecheck
npm run build && npm run check-offline
```

The dev server's mock takes `?scenario=<name>` in the URL to show a given state (empty list,
expired session, uploads, public URL, GitHub connect, …). The full list is `SCENARIOS` in
`apps/console/src/mocks/handlers.ts`.

`npm run build` + `preview` shows no "Connect an agent" guides, because the Dockerfile copies them
in. Build the image to see them (`packaging/images/build.sh --only web`).

## Debugging the API inside a VM

`runtime/stack.debug.yml` replaces the api service with a debugpy build and publishes port 5678.
Inside the VM, as root:

```bash
. /opt/eggie/.env && docker build -t eggie-api:debug \
  --build-arg SERVICE_IMAGE=ghcr.io/eggie-io/eggie-api:$EGGIE_VERSION \
  - < /opt/eggie/runtime/eggie_api/Dockerfile.debug
docker compose -f /opt/eggie/stack.yml -f /opt/eggie/runtime/stack.debug.yml up -d
```

Then attach to `127.0.0.1:5678` from the host. On WSL2, localhost forwarding makes that port
reachable.

To try a web image you pushed with `--tag dev` without cutting a release:

```bash
EGGIE_WEB_IMAGE=ghcr.io/eggie-io/eggie-web:dev \
  docker compose -f /opt/eggie/stack.yml up -d web
```

The next `get.sh` run puts the released image back.
