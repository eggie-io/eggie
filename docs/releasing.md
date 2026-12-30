# Releasing

The desktop app (`host/`) and the runtime (everything inside the VM) release separately.

Ship the desktop app before a runtime that drops something older apps send people to, such as
the console's local Agents tab and the macOS/Windows agent guides.

## The flow: dev, test, publish

Two branches. **`dev`** is the default branch: every pull request is merged there. **`main`** only
holds what is published. Two things on `main` reach users the moment they are merged, with no
release: `runtime/install/get.sh` (every app and VM runs it) and whatever a release workflow is
run on. That is why nothing untested goes there.

In Actions, **Run workflow** offers `dev` first, because it is the default branch. Leave it as it
is: **Release runtime** and **Release app** always release `main`. Started on `dev`, they start
themselves again on `main` (a second run in the list) and build nothing from `dev`. They refuse any
other branch.

1. **Merge into `dev`.** CI runs as it does for `main`.
2. **Use it.** Every merge that touches the runtime is built and pushed as the `dev` images
   (**Dev runtime** workflow). A test VM on the [dev channel](development.md#the-dev-channel)
   moves to each build by itself.
3. **Build a candidate.** Actions → **Release candidate** → Run workflow on `dev`. Nothing to
   type. It builds the same signed, notarized installers as a release, as the pre-release
   `app-vX.Y.Z-rc.N`. Nobody is offered a pre-release except a machine that already runs a
   candidate, or one with `EGGIE_APP_CANDIDATES=1` set. It
   [brings its own runtime](#which-runtime-an-app-brings): there is no command to run in the VM.
4. **Test the candidate** on clean machines. A bug is fixed on `dev` and the button is pressed
   again: that is `rc.2`. A candidate that was built is never replaced.
5. **Publish.** Open a pull request from `dev` into `main` titled `chore: release X.Y.Z` and
   merge it **with a merge commit, never a squash**: the release notes are read from each pull
   request's own merge commit. Then cut the runtime release and **after it** the app release on
   `main` as described below. The new public app takes a test VM off `dev` to the newest public
   runtime at once: with the app out first, that is an older runtime than the one we tested.
6. **Move `dev` on.** Bump `version` in `pyproject.toml` and `APP_VERSION` in
   `host/core/constants.py` on `dev` to the next number, so the next candidate has a name.

An urgent fix for a published release starts from `main`: branch, pull request into `main`,
candidate from `main` if it needs one, release, then merge `main` back into `dev`.

### Which runtime an app brings

| App | Runtime |
|---|---|
| Candidate built from `dev` | `dev` |
| Candidate built from `main` | newest public release |
| Public release | newest public release |

The candidate build stamps this next to its number (`APP_RUNTIME_REF`). A candidate from `dev`
sets a new VM up with the `dev` runtime and moves an existing one there on its first launch;
projects stay. When the app then updates to the public release, that VM goes back to the newest
public runtime. A move that fails leaves the VM as it was, writes the reason to `eggie.log` and is
tried again at the next launch.

A VM somebody put on `dev` [by hand](development.md#the-dev-channel) stays there: no app moves it
back. `EGGIE_RUNTIME_REF` in the app's environment always wins.

### Version numbers

- The code carries the plain number of the next release, `0.3.6`. Nobody writes `rc` into it:
  the candidate build stamps it (`scripts/ci/app_release.py stamp`), and
  `tests/host/test_app_version.py` fails if `APP_CANDIDATE` is ever committed non-empty.
- Candidates are `0.3.6-rc.1`, `0.3.6-rc.2`, numbered by the workflow from the tags.
- The public release is `0.3.6`. A published release is never rebuilt: a bug found after
  publishing is `0.3.7`.
- A candidate can only be built for a number that is not published yet. If the button says
  `app-v0.3.6 already exists`, step 6 was skipped.

Never untick **pre-release** on a candidate's GitHub release: the download links would start
offering it.

## How installed machines update

- **Runtime:** every VM checks at boot (`eggie-update.service`) and moves to the newest
  `runtime-vX.Y.Z` whose `runtime/release.json` `api` the host accepts (`/opt/eggie/host.json`).
  A host that finds an older API updates the runtime at once. A failed update keeps the old one.
  A running VM also checks about 10 minutes after boot and every 6 h (`eggie-update-check.timer`);
  when it sees a newer accepted release the console header shows **Update available**, and
  **Update now** runs the same update without a reboot. Projects keep running; branch-pinned installs are never offered.
- **Desktop app:** the app checks `app-vX.Y.Z` releases on launch and shows **Update**.

`runtime/install/get.sh` on `main` is what every host and every VM runs. Keep its env vars
(`EGGIE_RUNTIME_REPO`, `_REF`, `_REPAIR`, `_API`, `_UPDATE`), the marker
`/opt/eggie/runtime.version` and its exit codes backward compatible.

## Cut a runtime release

GitHub → **Actions** → **Release runtime** → **Run workflow**, version `X.Y.Z`. It releases `main`.

It runs the Python and web tests, freezes the skills (below), builds and pushes `eggie-api` and
`eggie-web` for amd64 and arm64 as `X.Y.Z`, then creates `runtime-vX.Y.Z`. The tag is the only place the version lives:
`install.sh` turns it into `EGGIE_VERSION` in `/opt/eggie/.env`, which `stack.yml` reads. Nothing
to bump in the repo. VMs pick it up at their next boot. It also creates a GitHub release for the
tag, not marked latest. If only that last step fails, re-running is refused (the tag exists);
create it by hand: `gh release create runtime-vX.Y.Z --verify-tag --latest=false --notes "…"`.

Release notes are generated by git-cliff from the Conventional Commit titles of PRs merged since
the last `runtime-v*` tag that touched `runtime/` or `packaging/images/`. PR titles must follow
the rule in [CLAUDE.md](../CLAUDE.md#commits).

Every change under `runtime/` needs a release to reach VMs, the in-VM CLI and agent instructions
included.

Skills live in `eggie-skills`. A runtime release ships one known version of them: the workflow
takes the newest commit of `eggie-skills` `main` at that moment and writes it into the `eggie-api`
image (label `io.eggie.skills`); the release notes name it. Every install, repair and update of
that release installs exactly that commit, and `/opt/eggie/skills.source` on a VM says which. A
merge into `eggie-skills` reaches users with the next runtime release. The dev channel installs
the newest skills, so merge skill changes early enough to try them there.

### Changing the API number

Only when a route the host calls changes incompatibly:

1. Bump `API_VERSION` in `runtime/eggie_api/constants.py` and `runtime/release.json`.
2. Release a desktop app whose `SUPPORTED_API` includes the new number **before** tagging the runtime,
   or no VM will install it.

The release number (the tag) and `API_VERSION` (the wire protocol) are different numbers. Never
merge them.

## Cut a desktop app release

1. `version` in `pyproject.toml` and `APP_VERSION` in `host/core/constants.py` already say
   `X.Y.Z`: they were bumped on `dev` after the previous release, and the candidates were built
   from them.
2. GitHub → **Actions** → **Release app** → **Run workflow**, version `X.Y.Z`. It releases `main`.

A release candidate is the same workflow, started by **Release candidate** on `dev`
(`release-candidate.yml` calls `release-app.yml`). `scripts/ci/app_release.py plan` decides what a
run may build: a public release only on `main` and only with the version typed in, a candidate on
`dev` or `main`.

It refuses a version that doesn't match both files, runs the Python tests, builds
`EggieSetup-X.Y.Z.exe`, `EggieSetup-X.Y.Z-arm64.pkg` and `EggieSetup-X.Y.Z-x86_64.pkg` on
Windows and macOS runners, then creates the `app-vX.Y.Z` release with them and `SHA256SUMS`.
Installed apps see the release as soon as it exists, so test a candidate on real machines before
step 2. The macOS packages are signed with a Developer ID, notarized and
stapled, and the job fails rather than publish one that isn't. The Windows installer, its
uninstaller, `eggie.exe` and `eggie-app.exe` are Authenticode-signed with the Certum cloud
certificate and timestamped, and that job too fails rather than publish an unsigned one.

### Windows signing setup

The key stays in Certum's cloud (SimplySign). The Windows job installs SimplySign Desktop, signs
in with a one-time code (`packaging/windows/simplysign.ps1`, codes from `totp.py`), builds signed,
checks every signature, and signs out. In **Settings → Environments → release**:

| Name | Kind | Value |
|---|---|---|
| `CERTUM_EMAIL` | secret | the SimplySign account e-mail |
| `CERTUM_OTPAUTH` | secret | the whole `otpauth://totp/...` line of the QR code shown when the SimplySign app was linked |
| `WINDOWS_CERT_THUMBPRINT` | variable | the certificate's SHA-1 thumbprint; optional, the job prints it in a notice when empty |

The `release` environment's deployment branches must allow `main` and `dev`: candidates are signed
on `dev`. A run from any other branch is refused before it starts. A required reviewer, when one
is set on the environment, is asked on every run, candidates included.

The e-mail and the otpauth line together sign anything in the certificate holder's name: keep them
only in this environment and a password manager. After a certificate renewal, update the thumbprint.
To move to a newer SimplySign Desktop, change its version and SHA-256 together in `simplysign.ps1`.

**Actions → Windows signing test → Run workflow** on `main` or `dev` runs just that Windows half and keeps
the signed installer as an artifact for a day, without releasing anything. Run it after setting or
rotating the secrets, after a renewal and after a SimplySign Desktop update.

A draft is never offered to anyone. A public number marked pre-release is offered to nobody
either. A candidate (`app-vX.Y.Z-rc.N`) is offered only to apps that are candidates themselves and
to machines with `EGGIE_APP_CANDIDATES=1`: `0.3.6-rc.1` moves to `0.3.6-rc.2` and then to `0.3.6`
through the **Update** button, and from there on follows public releases only. The service's
download endpoint skips pre-releases too.

`https://eggie.io/install.ps1` and `install.sh` (in `eggie-landing`) download the newest of these
installers and check it against `SHA256SUMS`. They rely on the installer names and on where each
installer puts `eggie`.

Release notes are generated by git-cliff from the Conventional Commit titles of PRs merged since
the last `app-v*` tag that touched `host/`, `packaging/windows/`, `packaging/macos/` or
`pyproject.toml`. PR titles must follow the rule in [CLAUDE.md](../CLAUDE.md#commits).

## Pin or repair a VM by hand

```powershell
wsl -d eggie-vm -u root -- bash -lc "curl -fsSL https://raw.githubusercontent.com/eggie-io/eggie/main/runtime/install/get.sh | EGGIE_RUNTIME_REF=runtime-vX.Y.Z bash"
```

```bash
limactl shell eggie-vm -- sudo bash -lc "curl -fsSL https://raw.githubusercontent.com/eggie-io/eggie/main/runtime/install/get.sh | EGGIE_RUNTIME_REF=runtime-vX.Y.Z bash"
```

Use `EGGIE_RUNTIME_REPAIR=1` instead to reinstall the current release. A VM installed from a
branch (not a `runtime-v*` tag) is never moved to a release by itself. It follows the images
pushed under the branch's own name, if there are any: that is the
[dev channel](development.md#the-dev-channel).
