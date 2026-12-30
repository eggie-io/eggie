# Building

Both installers use PyInstaller to freeze the host in one-dir mode. Before packaging, the build
runs the frozen binary (`eggie version`, then `eggie selfcheck`), so a missing bundled asset
fails the build instead of turning up during a user's setup. The version comes from
`pyproject.toml`. Before a build ships, test it by hand
on real machines.

## Windows installer

Build in PowerShell on Windows, from a Windows-side checkout (not `\\wsl$\...`). A Linux `.venv`
in a WSL checkout clashes with the Windows one.

```powershell
git clone <repo-url> C:\src\eggie; cd C:\src\eggie
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"      # PyInstaller, pywebview, pythonnet
winget install -e --id JRSoftware.InnoSetup

powershell -ExecutionPolicy Bypass -File .\packaging\windows\build.ps1
# → dist\EggieSetup-<version>.exe
```

`build.ps1` freezes `eggie.exe` (the CLI) and `eggie-app.exe` (the window) from `packaging\windows\eggie.spec`,
smoke-tests them, downloads Microsoft's WebView2 bootstrapper (so the build needs network access),
and packages everything with Inno Setup (`installer.iss`). If `ISCC.exe` isn't found, pass
`-InnoSetup "C:\Path\To\ISCC.exe"`.

The build is unsigned unless `EGGIE_SIGN_THUMBPRINT` names a code-signing certificate in
`CurrentUser\My`. Then `build.ps1` signs `eggie.exe` and `eggie-app.exe` with the Windows SDK's
`signtool` (timestamped by `http://time.certum.pl`), and Inno Setup signs the installer and its
uninstaller. To sign by hand, sign in to SimplySign Desktop first, so the Certum certificate is
in the store, and set the variable to its thumbprint.

The installer also installs WebView2 and adds an "Eggie" Start menu entry. On its last page it
offers an "Open Eggie" checkbox, which runs `eggie-app.exe setup`. The uninstaller runs
`eggie.exe uninstall --purge`, which destroys the VM and every project in it.

## macOS package

```bash
python3.12 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
bash packaging/macos/build.sh
# → dist/EggieSetup-<version>-<arch>.pkg
sudo installer -pkg dist/EggieSetup-<version>-<arch>.pkg -target /
```

- **Native architecture only.** An Apple Silicon build refuses to install on Intel; an Intel Mac
  needs its own build.
- The package installs `Eggie.app` into `/Applications`, links `eggie` into your PATH and opens
  the app as the logged-in user (not for `sudo installer -pkg` from a terminal). The app, or
  `eggie setup --headless`, builds the VM. The package's scripts run as root, but Lima keeps VMs
  per user, so the installer can't build the VM itself.
- You don't need to install Lima yourself. Setup downloads a checksum-verified copy into
  `~/.local/share/eggie/lima/`.
- To remove everything, including the VM and its projects, run
  `bash packaging/macos/uninstall.sh` as yourself, not with `sudo`.

## Container images

The VM runs two images of ours, `eggie-api` and `eggie-web`. They're built together and share
one version: the runtime tag's. Releases build them in CI (`docs/releasing.md`); locally:

```bash
packaging/images/build.sh                              # native arch, loaded into local docker
packaging/images/build.sh --only web                   # one image
packaging/images/build.sh --push --tag try-x --only web  # throwaway tag to try in a VM (not `dev`: that is the dev channel)
```

Pushing needs `docker buildx` and `docker login ghcr.io`, and either `--version X.Y.Z` (what the
release workflow passes) or `--tag`. The web image needs `--build-context fixtures=tests/fixtures` and
`--build-context agents=runtime/agents`, so build
it with this script rather than a bare `docker build runtime/web`, which fails.
