# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

PROJECT IS UNDER DEVELOPMENT. DO NOT WORRY ABOUT BACKWARD COMPATIBILITY

## What this is

A PoC (`eggie`) that creates a managed Linux VM (Ubuntu 24.04), installs Docker inside it, runs
any `docker-compose` project in the guest, and hands back a working URL on the host. Windows/WSL2
is the primary platform. macOS/Lima is **confirmed once, still mostly unverified** (a VM booted and
finished the runtime install on Apple Silicon; nobody has recorded a full `create_vm` → `verify`
run) — see `../eggie-resources/ops/macos-status.md`.

Each layer has its own CLAUDE.md with the detail; read the one for the tree you are touching:
`host/`, `host/desktop/`, `runtime/`, `runtime/install/`, `runtime/eggie_api/`, `runtime/web/`.

## Architecture shape: the host is a VM shell, the runtime is everything inside

Two halves, shipped and versioned independently:

- **Host** (`host/`, a PyInstaller-frozen desktop binary) — creates and runs the VM, runs one
  bootstrap command in it (fetch `EGGIE_RUNTIME_URL` → `bash`), reads the token, forwards ports,
  talks to the API over HTTP, and to the Eggie service for sign-in, kitchens and agent keys. It
  holds no guest files and no knowledge of what the runtime installs.
- **Runtime** (`runtime/`) — everything inside the VM: Docker, the Traefik + API stack, the browser
  console, the in-VM `eggie` CLI, coding-agent instructions and skills. Released as `runtime-v*`
  tags. The same `get.sh` provisions a cloud VM.

```
host CLI / desktop  →  ApiClient (urllib)  →  127.0.0.1:39099 → API (FastAPI in the VM)
                    →  VmProvider.exec()   →  guest: runtime bootstrap, token read
host localhost:39080 ──────────────────────→  Traefik :39080 → projects, console (/), API (/api)
public URL (optional) → Eggie service's Cloudflare tunnel → `tunnel` container → Traefik
```

**The seam is a fixed contract and nothing else:** token path `/opt/eggie/api.token`, API port +
`/health`'s `api` number, edge port, `/opt/eggie/runtime.version`, `/opt/eggie/host.json` (host →
VM, the API numbers it accepts), `/opt/eggie/runtime.by-app` (the branch an app, not a person, put
the VM on), `runtime/release.json`'s `api`, `get.sh`'s exit code 75 (blocked
network). A change inside the VM must
never need a host release; if it does, the logic is on the wrong side. Before adding a host CLI
command or a host-side guest asset, check the phased plan: Phase 1 (MVP) is moving toward no host
CLI and SSH-only access, not away from it.

## Cross-cutting invariants (enforced by tests)

- **`host/` never imports `eggie_api`, and vice versa.** They ship as separate artifacts (frozen
  binary vs. Docker image). `tests/host/test_no_api_import.py`,
  `tests/runtime/api/test_no_host_import.py`.
- **No platform branching outside `host/providers/`.** `tests/test_no_platform_leak.py` fails on
  `sys.platform` / `platform.system()` / `os.name` anywhere else in `host/` or `runtime/eggie_api/`.
  Push the difference into a provider method.
- **Shared constants are declared on each side and held equal** by `tests/test_constants_agree.py`
  (ports, `SUPPORTED_API` vs `API_VERSION`, SSH port). The runtime release number is not one of
them: it lives only in the `runtime-v*` tag (see `runtime/CLAUDE.md`). When you change one,
  run it.
- **Tests reach repo files via `__file__`, never a cwd-relative `Path("host")`** — that passes
  vacuously from another directory and has bitten this repo three times. Boundary tests also assert
  they scanned something.

## Commands

Needs Python 3.12+ — a bare `python3` may be older and fails at collection with an f-string
`SyntaxError`. Use the repo's `.venv` (`.venv/bin/python -m pytest`).

```bash
pip install -e ".[dev]"

python3 -m pytest -q                                   # full Python suite (well under a minute)
python3 -m pytest tests/runtime/api/test_project.py -q # one file
python3 -m pytest -k classify -q                       # by name
```

`pyproject.toml` puts `runtime/` on `pythonpath`, so tests import `eggie_api` directly. All Python
tests live under the top-level `tests/` (mirroring `host/` and `runtime/`); the web UI has its own
Vitest suite — see `runtime/web/CLAUDE.md`. There is no linter or formatter configured.

In the WSL sandbox `/tmp/pytest-of-$USER` is root-owned, which breaks `tmp_path`; prefix with
`TMPDIR=<writable dir>`.

## Testing conventions

- No test spawns `wsl.exe`/`limactl`, touches a real VM, or reaches the network. Fakes are injected
  (`FakeRunner` recording argv, `FakeProvider`, fake cloud/GitHub servers); assertions are about
  **constructed argv and decoded output**, not side effects.
- The exception: runtime shell scripts run under real `bash` against fakes on `PATH`
  (see `runtime/install/CLAUDE.md`). The live-VM acceptance run covers apt, NodeSource, npm, ghcr.

## Conventions

- Python 3.12+, `from __future__ import annotations`, frozen dataclasses for value types.
- Packaging lives in `packaging/<platform>/` (Inno Setup on Windows, `pkgbuild`/`productbuild` on
  macOS); images in `packaging/images/build.sh`. Manual release gates: `../eggie-resources/ops/release-testing.md`.
- Gotchas go in the CLAUDE.md of the layer they belong to, under "Things that will bite you". Add
  one when you hit it, but first try to remove it in code or pin it with a test plus a comment
  where it runs; note only what neither can carry.

## Branches

`dev` is the default branch: every PR targets it. `main` only holds what is published and moves
by a `dev` → `main` release merge (a merge commit, never a squash) or an urgent fix that is merged
back into `dev`. Merging into `main` is not harmless: `runtime/install/get.sh` there is live for
every installed app and VM. The flow, the dev channel and release candidates are in
`docs/releasing.md` and `docs/development.md`.

## Commits

PRs land as merge commits, and release notes (`cliff.toml`) take one line per merged PR from its
**PR title**. The rule below is for the PR title; CI (`.github/workflows/pr-title.yml`) rejects
one that breaks it. Commits inside a branch never reach the notes and can stay free-form.

- Conventional Commits: `type(scope)?: subject`, optional `!` before the colon.
- The subject goes into release notes verbatim: say what changed for the user, not the code.
- `feat` = new user-visible behaviour, `fix` = user-facing bug, `perf` = faster/lighter.
- `chore`, `refactor`, `test`, `docs`, `ci`, `build`, `revert` never appear in notes.
- `!` marks an incompatible change, e.g. an `API_VERSION` bump: `feat!: …`.
- Good: `fix(console): Projects list no longer jumps when a project starts`
- Bad: `fix: handle null in useProjects` (code, not user), `[Runtime][Bug] No link to the kitchen`
  (the issue title, not a change).
- A PR that changes both host and runtime shows up in both streams' notes.

## Docs

- `docs/README.md` indexes the human how-tos: `development.md`, `building.md`, `releasing.md`,
  `vm.md`, `site-mode.md`, `security.md`. Keep them in step when a command or path they name
  changes.
- Internal docs live in the private sibling repo `../eggie-resources/`, never here:
  `../eggie-resources/ops/release-testing.md`, `../eggie-resources/ops/macos-status.md`,
  `../eggie-resources/ops/releasing-internal.md` (first-release checklist) and
  `../eggie-resources/service/` (site-mode service contract, full site security notes).
- Superpowers specs and plans do NOT live in this repo (it is public). Always write them to
  the sibling repo `../eggie-resources/superpowers/`:
  - specs: `../eggie-resources/superpowers/specs/YYYY-MM-DD-<topic>-design.md`
  - plans: `../eggie-resources/superpowers/plans/YYYY-MM-DD-<feature-name>.md`
  Commit them in `eggie-resources`, never in this repo. Never create `docs/superpowers/` here.
  Older specs and plans are there too; read them there.
- `.superpowers/sdd/` (gitignored) stays here as the per-task execution ledger.
- `docs/architecture.md` is the high-level map for humans; keep it in step when the seam, the
  stack or the update flow changes. `docs/roadmap.md` **does not exist** — check `ls docs/` before
  trusting a pointer to it. Phase 1 (MVP) fixes what exists (repo split, no host CLI, SSH-only access,
  autostart, self-update, signing) and adds accounts, a web app, secrets and public URLs; Phases 2
  and 3 are VPS deploys, paid plans and an own cloud.
- Top-level `agent/`, `engine/`, `tests/agent/`, `tests/engine/` are untracked `__pycache__`
  leftovers from old layouts — ignore them.
