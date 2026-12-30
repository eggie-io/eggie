"""The boot unit's choice of what to accept, and what it hands get.sh."""
import os
import subprocess
from pathlib import Path

import pytest

from tests.runtime.test_branch_images import BOTH_NEW, NEW, OLD, build_line, ghcr

ROOT = Path(__file__).resolve().parents[2]
BOOT = ROOT / "runtime" / "install" / "lib" / "boot-update.sh"
BRANCH_IMAGES = BOOT.parent / "branch-images.sh"


def _root(tmp_path, *, host_json=None, release='{"api": 1}', installed="runtime-v0.1.0"):
    root = tmp_path / "opt-eggie"
    (root / "runtime").mkdir(parents=True)
    if host_json is not None:
        (root / "host.json").write_text(host_json)
    if release is not None:
        (root / "runtime" / "release.json").write_text(release)
    if installed:
        (root / "runtime.version").write_text(installed + "\n")
    (root / "runtime.env").write_text(
        "EGGIE_RUNTIME_URL=https://example.invalid/get.sh\n"
        "EGGIE_RUNTIME_REPO=https://example.invalid/repo\n")
    return root


def _accepted(tmp_path, **kw):
    root = _root(tmp_path, **kw)
    script = BOOT.read_text().replace("/opt/eggie", str(root))
    return subprocess.run(["bash", "-c", script + "\naccepted_api"],
                          env={**os.environ, "EGGIE_BOOT_UPDATE_SOURCED": "1"},
                          capture_output=True, text=True)


def test_boot_update_is_valid_bash():
    assert subprocess.run(["bash", "-n", str(BOOT)]).returncode == 0


def test_the_hosts_list_is_what_gets_accepted(tmp_path):
    result = _accepted(tmp_path, host_json='{"supported_api": [1, 2]}')
    assert result.stdout.strip() == "1,2"


def test_without_a_host_the_installed_api_is_kept(tmp_path):
    result = _accepted(tmp_path, host_json=None, release='{"api": 3}')
    assert result.stdout.strip() == "3"


def test_a_malformed_host_file_falls_back_to_the_installed_api(tmp_path):
    result = _accepted(tmp_path, host_json='{"supported_api": "all"}', release='{"api": 1}')
    assert result.stdout.strip() == "1"


def test_nothing_to_go_on_is_a_failure_not_an_empty_list(tmp_path):
    result = _accepted(tmp_path, host_json=None, release=None)
    assert result.returncode != 0
    assert result.stdout.strip() == ""


def _run(tmp_path, *, installed="runtime-v0.1.0", prev_version=None, running=None, build=None,
         url=None, **fakes):
    root = _root(tmp_path, host_json='{"supported_api": [1]}', installed=installed)
    if prev_version:
        (root / "runtime.prev.version").write_text(prev_version + "\n")
    if running:
        (root / ".env").write_text(f"EGGIE_VERSION={running}\n")
    if build:
        (root / "runtime.build").write_text(build)
    if url:
        (root / "runtime.env").write_text(
            f"EGGIE_RUNTIME_URL={url}\nEGGIE_RUNTIME_REPO=https://example.invalid/repo\n")
    # The fetched "get.sh" reports what it was handed.
    get_sh = ("echo 'echo \"url=$EGGIE_RUNTIME_URL api=$EGGIE_RUNTIME_API "
              "update=$EGGIE_RUNTIME_UPDATE repo=$EGGIE_RUNTIME_REPO ref=$EGGIE_RUNTIME_REF from=$EGGIE_RUNTIME_FROM\"'")
    bin_dir = ghcr(tmp_path, other_urls=get_sh, **fakes)
    lib = root / "runtime" / "install" / "lib"
    lib.mkdir(parents=True)
    (lib / "branch-images.sh").write_text(BRANCH_IMAGES.read_text())
    script = BOOT.read_text().replace("/opt/eggie", str(root))
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
           "EGGIE_RUNTIME_REF": "leaked"}
    return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)


def test_the_update_runs_get_sh_in_update_mode_from_the_recorded_source(tmp_path):
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert ("url=https://example.invalid/get.sh api=1 update=1 "
            "repo=https://example.invalid/repo ref=") in result.stdout


def test_get_sh_is_told_which_runtime_the_update_was_decided_from(tmp_path):
    # The app may move the VM while this one waits for the network or the lock.
    assert "from=runtime-v0.1.0" in _run(tmp_path).stdout


def test_a_vm_installed_from_a_branch_is_left_alone(tmp_path):
    # It runs a release's images: the branch has none of its own to follow.
    result = _run(tmp_path, installed="feature/x", running="0.1.0")
    assert result.returncode == 0
    assert "update=1" not in result.stdout
    assert not (tmp_path / "curl.log").exists()


def test_a_branch_whose_images_moved_is_installed_again_by_name(tmp_path):
    # The dev channel: get.sh is told the branch, or it would move to a release.
    result = _run(tmp_path, installed="dev", running="dev", remote=BOTH_NEW, build=build_line(OLD))
    assert result.returncode == 0, result.stderr
    assert ("url=https://example.invalid/get.sh api=1 update=1 "
            "repo=https://example.invalid/repo ref=dev") in result.stdout


def test_a_branch_whose_images_are_current_is_left_alone(tmp_path):
    result = _run(tmp_path, installed="dev", running="dev", remote=BOTH_NEW, build=build_line(NEW))
    assert result.returncode == 0, result.stderr
    assert "update=1" not in result.stdout
    assert "images are current" in result.stdout


def test_a_branch_is_left_alone_when_ghcr_cannot_say(tmp_path):
    result = _run(tmp_path, installed="dev", running="dev", remote=BOTH_NEW, build=build_line(OLD),
                  offline=True)
    assert result.returncode != 0
    assert "update=1" not in result.stdout


def test_a_vm_left_without_a_marker_by_an_interrupted_update_is_updated(tmp_path):
    # get.sh puts the previous release back before it updates again.
    result = _run(tmp_path, installed="", prev_version="runtime-v0.1.0")
    assert result.returncode == 0, result.stderr
    assert "update=1" in result.stdout


def test_a_branch_update_cut_short_is_repaired_even_when_its_images_are_current(tmp_path):
    result = _run(tmp_path, installed="", prev_version="dev", running="dev",
                  remote=BOTH_NEW, build=build_line(NEW))
    assert result.returncode == 0, result.stderr
    assert "update=1" in result.stdout and "ref=dev" in result.stdout


def test_a_half_pushed_build_is_not_installed_and_says_so(tmp_path):
    result = _run(tmp_path, installed="dev", running="dev", build=build_line(OLD),
                  remote={"eggie-api:dev": NEW, "eggie-web:dev": OLD})
    assert result.returncode != 0
    assert "update=1" not in result.stdout
    assert "still being published" in result.stderr


def test_a_branch_waits_for_a_network_that_comes_up_after_the_unit(tmp_path):
    result = _run(tmp_path, installed="dev", running="dev", remote=BOTH_NEW, build=build_line(OLD),
                  offline=2)
    assert result.returncode == 0, result.stderr
    assert "update=1" in result.stdout


@pytest.mark.parametrize("recorded, used", [
    # What the desktop app passes on every install and repair, and get.sh's own default.
    ("https://raw.githubusercontent.com/eggie-io/eggie/main/runtime/install/get.sh",
     "https://raw.githubusercontent.com/eggie-io/eggie/dev/runtime/install/get.sh"),
    ("https://github.com/eggie-io/eggie/raw/main/runtime/install/get.sh",
     "https://github.com/eggie-io/eggie/raw/dev/runtime/install/get.sh"),
])
def test_a_branch_updates_with_its_own_get_sh_not_mains(tmp_path, recorded, used):
    result = _run(tmp_path, installed="dev", running="dev", remote=BOTH_NEW, build=build_line(OLD),
                  url=recorded)
    assert f"url={used} " in result.stdout, result.stderr


def test_a_release_updates_with_mains_get_sh(tmp_path):
    url = "https://raw.githubusercontent.com/eggie-io/eggie/main/runtime/install/get.sh"
    assert f"url={url} " in _run(tmp_path, url=url).stdout


def test_the_boot_update_reads_the_file_the_host_writes():
    from host.core import constants
    assert constants.HOST_JSON in BOOT.read_text()
