"""packaging/agent-ready/install.sh under real bash, against fakes on PATH.

The script is what a coding agent pipes into bash on someone's Mac, so the
two things it must never get wrong are which release it picks and that it
opens nothing whose checksum the release does not vouch for.
"""
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "packaging" / "agent-ready"
SCRIPT = FOLDER / "install.sh"
PKG = b"a package"

RELEASES = [
    {"tag_name": "runtime-v9.9.9", "draft": False, "prerelease": False},
    {"tag_name": "app-v0.10.0", "draft": False, "prerelease": True},
    {"tag_name": "app-v0.9.9", "draft": True, "prerelease": False},
    {"tag_name": "app-v0.3.1", "draft": False, "prerelease": False,
     "body": "notes, with commas", "assets": [{"name": "EggieSetup-0.3.1.exe"}]},
    {"tag_name": "app-v0.3.10", "draft": False, "prerelease": False},
    {"tag_name": "app-v0.3.9", "draft": False, "prerelease": False},
]


def _fake(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def run(tmp_path, *, releases_text, sums_hash, machine="arm64", installs=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    served = tmp_path / "served"
    served.mkdir()
    (served / "releases").write_text(releases_text)
    (served / "EggieSetup-0.3.10-arm64.pkg").write_bytes(PKG)
    (served / "EggieSetup-0.3.10-x86_64.pkg").write_bytes(PKG)
    (served / "SHA256SUMS").write_text(
        f"{sums_hash}  EggieSetup-0.3.10-arm64.pkg\n{sums_hash}  EggieSetup-0.3.10-x86_64.pkg\n")
    log = tmp_path / "log"
    cli = tmp_path / "eggie"
    # curl [-H ..] -fsSL [-o FILE] URL: serve the file the URL's last part names.
    _fake(bin_dir, "curl", f'''
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; -H) shift ;; -*) ;; *) url="$1" ;; esac
  shift
done
echo "curl $url" >> "{log}"
file="{served}/$(basename "${{url%%\\?*}}")"
[ -f "$file" ] || exit 22
if [ -n "$out" ]; then cp "$file" "$out"; else cat "$file"; fi
''')
    _fake(bin_dir, "uname", f'[ "$1" = "-s" ] && echo Darwin || echo {machine}\n')
    made = (f'printf \'#!/bin/bash\\necho "eggie 0.3.10"\\n\' > "{cli}"; chmod +x "{cli}"'
            if installs else "true")
    _fake(bin_dir, "open", f'echo "open $1" >> "{log}"\n{made}\n')
    _fake(bin_dir, "sleep", "exit 0\n")
    script = SCRIPT.read_text().replace(
        'cli="/Applications/Eggie.app/Contents/MacOS/eggie"', f'cli="{cli}"')
    assert str(cli) in script, "install.sh no longer names the app's CLI the way this test expects"
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TMPDIR": str(tmp_path),
           "EGGIE_RELEASES_URL": "https://example.invalid/releases?per_page=100",
           "EGGIE_INSTALL_WAIT": "10"}
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    return result, (log.read_text() if log.exists() else "")


GOOD = hashlib.sha256(PKG).hexdigest()


@pytest.mark.parametrize("releases_text", [
    json.dumps(RELEASES), json.dumps(RELEASES, indent=2)], ids=["compact", "pretty"])
def test_it_installs_the_newest_released_app_and_names_its_cli(tmp_path, releases_text):
    result, log = run(tmp_path, releases_text=releases_text, sums_hash=GOOD)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "releases/download/app-v0.3.10/EggieSetup-0.3.10-arm64.pkg" in log
    assert "open " in log and "EggieSetup-0.3.10-arm64.pkg" in log.split("open ")[1]
    assert "EGGIE_WAITING" in result.stdout
    assert "EGGIE_INSTALLED: 0.3.10" in result.stdout
    assert "EGGIE_CLI: " in result.stdout


def test_an_intel_mac_gets_the_intel_package(tmp_path):
    result, log = run(tmp_path, releases_text=json.dumps(RELEASES), sums_hash=GOOD,
                      machine="x86_64")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "EggieSetup-0.3.10-x86_64.pkg" in log


def test_a_package_that_fails_its_checksum_is_never_opened(tmp_path):
    result, log = run(tmp_path, releases_text=json.dumps(RELEASES), sums_hash="0" * 64)
    assert result.returncode == 1
    assert "EGGIE_INSTALL_FAILED" in result.stdout and "checksum" in result.stdout
    assert "open " not in log


def test_it_gives_up_when_the_person_never_finishes_the_installer(tmp_path):
    result, _ = run(tmp_path, releases_text=json.dumps(RELEASES), sums_hash=GOOD,
                    installs=False)
    assert result.returncode == 1
    assert "EGGIE_INSTALL_FAILED" in result.stdout and "not finished" in result.stdout


def test_no_app_release_is_a_sentence_not_a_crash(tmp_path):
    result, log = run(tmp_path, releases_text=json.dumps(RELEASES[:3]), sums_hash=GOOD)
    assert result.returncode == 1
    assert "EGGIE_INSTALL_FAILED: No Eggie release" in result.stdout
    assert "open " not in log


def test_the_instructions_name_commands_and_scripts_that_exist():
    text = (FOLDER / "agent-ready.md").read_text()
    for script in ("install.ps1", "install.sh"):
        assert (FOLDER / script).is_file()
        assert f"https://eggie.io/{script}" in text
    import inspect

    import host.cli as cli
    for agent in ("claude", "codex", "cursor"):
        assert f"eggie agent connect {agent}" in text
    # The signature, not --help: CI draws the help with colour codes inside the flags.
    params = inspect.signature(cli.agent_connect).parameters
    for flag in ("--kitchen", "--remove"):
        assert flag in text and flag.lstrip("-") in params
