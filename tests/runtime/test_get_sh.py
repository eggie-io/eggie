"""get.sh's choice of which runtime to install, and that it actually runs when
fetched the ways it is fetched. The download and apt steps need a network and
are covered by the live-VM acceptance run."""
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from host.core import constants
from tests.runtime.test_branch_images import BOTH_NEW, NEW, OLD, build_line, ghcr

ROOT = Path(__file__).resolve().parents[2]
GET = ROOT / "runtime" / "install" / "get.sh"
BRANCH_IMAGES = ROOT / "runtime" / "install" / "lib" / "branch-images.sh"
IMAGE_VERSION = ROOT / "runtime" / "install" / "lib" / "image-version.sh"
REPO = "https://example.invalid/eggie"


def _bin(tmp_path: Path, **scripts: str) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in scripts.items():
        path = bin_dir / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _git_listing(tmp_path: Path, tags, code: int = 0) -> str:
    listing = tmp_path / "tags.txt"
    listing.write_text("".join(f"{'0' * 40}\trefs/tags/{t}\n" for t in tags))
    return f"cat '{listing}'\nexit {code}\n"


def _curl_serving(tmp_path: Path, releases: dict) -> str:
    # releases: tag -> release.json body, or None for a tag without the file.
    lines = []
    for tag, body in releases.items():
        if body is not None:
            (tmp_path / f"{tag}.json").write_text(body)
            lines.append(f'*/raw/{tag}/runtime/release.json) cat "{tmp_path / (tag + ".json")}"; exit 0 ;;')
    return ('for last; do :; done\ncase "$last" in\n' + "\n".join(lines)
            + '\n*) exit 22 ;;\nesac\n')


def _resolve(tmp_path, *, tags=(), git_code=0, installed="", releases=None, **env):
    marker = tmp_path / "runtime.version"
    if installed:
        marker.write_text(installed + "\n")
    fakes = {"git": _git_listing(tmp_path, tags, git_code)}
    if releases is not None:
        fakes["curl"] = _curl_serving(tmp_path, releases)
    environ = _bin(tmp_path, **fakes)
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE"):
        environ.pop(name, None)
    environ.update(env)
    return subprocess.run(
        ["bash", "-c", f'source "{GET}" && resolve_ref "{REPO}" "{marker}"'],
        env=environ, capture_output=True, text=True)


def test_get_sh_is_valid_bash():
    result = subprocess.run(["bash", "-n", str(GET)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_the_highest_runtime_tag_wins_by_version_not_by_text(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.9.0", "runtime-v0.10.0", "runtime-v0.2.1"])
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "runtime-v0.10.0"


def test_a_pre_release_tag_never_outranks_a_plain_release(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v1.0.0-rc1", "runtime-v1.0.0", "runtime-v0.9.0"])
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "runtime-v1.0.0"


def test_an_explicit_ref_wins_over_every_tag(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.3.0"], EGGIE_RUNTIME_REF="feature/x")
    assert result.stdout.strip() == "feature/x"


def test_a_repair_keeps_the_installed_ref_instead_of_upgrading(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.3.0"], installed="runtime-v0.2.0",
                      EGGIE_RUNTIME_REPAIR="1")
    assert result.stdout.strip() == "runtime-v0.2.0"


def test_a_repair_with_nothing_installed_installs_the_latest(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.3.0"], EGGIE_RUNTIME_REPAIR="1")
    assert result.stdout.strip() == "runtime-v0.3.0"


def test_a_repository_without_runtime_tags_is_a_plain_failure(tmp_path):
    result = _resolve(tmp_path, tags=[])
    assert result.returncode != 0
    assert "no runtime-v" in result.stderr


def test_an_unreachable_repository_is_a_plain_failure(tmp_path):
    result = _resolve(tmp_path, tags=[], git_code=128)
    assert result.returncode != 0
    assert "could not reach" in result.stderr


def test_the_newest_release_speaking_an_accepted_api_wins_over_a_newer_one_that_does_not(tmp_path):
    result = _resolve(tmp_path,
                      tags=["runtime-v0.9.0", "runtime-v0.10.0", "runtime-v1.0.0"],
                      releases={"runtime-v1.0.0": '{"api": 2}',
                                "runtime-v0.10.0": '{"api": 1}',
                                "runtime-v0.9.0": '{"api": 1}'},
                      EGGIE_RUNTIME_API="1")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "runtime-v0.10.0"


def test_any_listed_api_is_accepted(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.1.0", "runtime-v0.2.0"],
                      releases={"runtime-v0.2.0": '{"api": 2}', "runtime-v0.1.0": '{"api": 1}'},
                      EGGIE_RUNTIME_API="1,2")
    assert result.stdout.strip() == "runtime-v0.2.0"


def test_a_release_without_release_json_is_skipped(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.0.7", "runtime-v0.1.0"],
                      releases={"runtime-v0.1.0": None, "runtime-v0.0.7": '{"api": 1}'},
                      EGGIE_RUNTIME_API="1")
    assert result.stdout.strip() == "runtime-v0.0.7"


def test_no_release_speaking_an_accepted_api_is_a_plain_failure(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.1.0"],
                      releases={"runtime-v0.1.0": '{"api": 1}'},
                      EGGIE_RUNTIME_API="2")
    assert result.returncode != 0
    assert "speaks api 2" in result.stderr


def test_an_explicit_ref_is_installed_without_an_api_check(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.1.0"], releases={},
                      EGGIE_RUNTIME_API="1", EGGIE_RUNTIME_REF="feature/x")
    assert result.stdout.strip() == "feature/x"


def test_a_repair_keeps_the_installed_ref_even_with_an_api_list(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.3.0"], installed="runtime-v0.2.0",
                      releases={"runtime-v0.3.0": '{"api": 1}'},
                      EGGIE_RUNTIME_API="1", EGGIE_RUNTIME_REPAIR="1")
    assert result.stdout.strip() == "runtime-v0.2.0"


def test_an_api_list_that_is_not_numbers_is_refused(tmp_path):
    result = _resolve(tmp_path, tags=["runtime-v0.1.0"],
                      releases={"runtime-v0.1.0": '{"api": 1}'},
                      EGGIE_RUNTIME_API="1;rm")
    assert result.returncode != 0
    assert "EGGIE_RUNTIME_API" in result.stderr


@pytest.mark.parametrize("how", ["bash -c", "stdin"])
def test_fetching_the_script_runs_the_install_not_just_its_functions(tmp_path, how):
    # The host runs it with `bash -c "$script"`, a cloud VM with `curl | bash`;
    # a sourcing guard that misfires there would define functions and exit 0.
    root = tmp_path / "opt-eggie"
    root.mkdir()
    environ = _bin(tmp_path, dpkg="exit 0\n", curl="exit 22\n",
                   git=_git_listing(tmp_path, ["runtime-v0.1.0"]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE"):
        environ.pop(name, None)
    script = GET.read_text().replace("/opt/eggie", str(root))
    if how == "bash -c":
        result = subprocess.run(["bash", "-c", script], env=environ,
                                capture_output=True, text=True)
    else:
        result = subprocess.run(["bash"], input=script, env=environ,
                                capture_output=True, text=True)
    assert result.returncode != 0
    assert "could not download Eggie runtime runtime-v0.1.0" in result.stderr


def _archive_with_install_sh(tmp_path: Path, ref: str, body: str) -> Path:
    tar_path = tmp_path / "archive.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        data = body.encode()
        info = tarfile.TarInfo(name=f"eggie-{ref}/runtime/install/install.sh")
        info.size = len(data)
        tar.addfile(tarinfo=info, fileobj=__import__("io").BytesIO(data))
    return tar_path


@pytest.mark.parametrize("repair", [False, True])
def test_a_successful_install_exits_zero_and_hands_install_sh_the_ref(tmp_path, repair):
    # A regression test for a trap that referenced an out-of-scope local
    # variable: under set -u it turned every successful install into exit 1.
    root = tmp_path / "opt-eggie"
    root.mkdir()
    script = GET.read_text().replace("/opt/eggie", str(root))

    ref = "runtime-v0.1.0"
    tar_path = _archive_with_install_sh(
        tmp_path, ref, '#!/usr/bin/env bash\necho "install.sh args: $*"\n')

    def make_curl(archive_path):
        # curl -fsSL <url> -o <dest>: $1=-fsSL $2=url $3=-o $4=dest
        return f"cp '{archive_path}' \"$4\"\n"

    environ = _bin(tmp_path, dpkg="exit 0\n", curl=make_curl(tar_path),
                   git=_git_listing(tmp_path, [ref]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE"):
        environ.pop(name, None)
    expected_args = ref
    if repair:
        environ["EGGIE_RUNTIME_REPAIR"] = "1"
        (root / "runtime.version").write_text(ref + "\n")
        expected_args += " --repair"

    result = subprocess.run(["bash", "-c", script], env=environ,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert f"install.sh args: {expected_args}" in result.stdout
    assert (root / "runtime" / "install" / "install.sh").exists()


def test_an_archive_without_the_runtime_is_a_plain_failure(tmp_path):
    # Archive with GitHub shape (top-level directory) but no runtime/ inside.
    tar_path = tmp_path / "archive.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        info = tarfile.TarInfo(name="eggie-runtime-v0.1.0/host/readme.txt")
        info.size = 5
        tar.addfile(tarinfo=info, fileobj=__import__("io").BytesIO(b"hello"))

    def make_curl(archive_path):
        # curl -fsSL <url> -o <dest>: $1=-fsSL $2=url $3=-o $4=dest
        return f"cp '{archive_path}' \"$4\"\n"

    root = tmp_path / "opt-eggie"
    root.mkdir()
    environ = _bin(tmp_path, dpkg="exit 0\n", curl=make_curl(tar_path),
                   git=_git_listing(tmp_path, ["runtime-v0.1.0"]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE"):
        environ.pop(name, None)

    script = GET.read_text().replace("/opt/eggie", str(root))
    result = subprocess.run(["bash", "-c", script], env=environ,
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert "runtime-v0.1.0" in result.stderr
    assert "no runtime/" in result.stderr


def _archive(tmp_path: Path, ref: str, install_body: str, *, stack="services: {}\n", api=1) -> Path:
    import io
    tar_path = tmp_path / f"{ref}.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        for name, body in {"runtime/install/install.sh": install_body,
                           "runtime/install/lib/image-version.sh": IMAGE_VERSION.read_text(),
                           "runtime/install/lib/branch-images.sh": BRANCH_IMAGES.read_text(),
                           "runtime/release.json": f'{{"api": {api}}}',
                           "runtime/stack.yml": stack}.items():
            data = body.encode()
            info = tarfile.TarInfo(name=f"eggie-{ref}/{name}")
            info.size = len(data)
            tar.addfile(tarinfo=info, fileobj=io.BytesIO(data))
    return tar_path


def _update_run(tmp_path, *, installed="runtime-v0.1.0", latest="runtime-v0.2.0",
                pull_code=0, install_code=0, update=True, tags=None, unreachable_release=None,
                old_install_code=0, crashed_mid_swap=False, interrupted=False, **env):
    """Runs get.sh against a fake /opt/eggie with runtime-v0.1.0 installed."""
    root = tmp_path / "opt-eggie"
    (root / "runtime" / "install").mkdir(parents=True)
    (root / "runtime" / "install" / "install.sh").write_text(
        f'#!/usr/bin/env bash\necho "old install.sh $*"\necho "$1" > "{root}/runtime.version"\n'
        f'exit {old_install_code}\n')
    (root / "runtime" / "keep-me").write_text("old runtime")
    if crashed_mid_swap:
        (root / "runtime").rename(root / "runtime.prev")
    if interrupted:
        # Killed after the swap, before the new install.sh wrote its marker.
        (root / "runtime").rename(root / "runtime.prev")
        (root / "runtime.prev.version").write_text(installed + "\n")
        (root / "runtime" / "install").mkdir(parents=True)
        (root / "runtime" / "half-installed").write_text("new runtime")
        installed = ""
    for kept in ("api.token", "state.db", "host.json"):
        (root / kept).write_text(kept)
    (root / "projects" / "app").mkdir(parents=True)
    if installed:
        (root / "runtime.version").write_text(installed + "\n")
    new_install = (f'#!/usr/bin/env bash\nrm -f "{root}/runtime.version"\n'
                   f'echo "new install.sh $*"\nexit {install_code}\n'
                   if install_code else
                   f'#!/usr/bin/env bash\necho "new install.sh $*"\n'
                   f'echo "prev=$(cat "{root}/runtime.prev.version" 2>/dev/null)"\n'
                   f'echo "$1" > "{root}/runtime.version"\n')
    tar_path = _archive(tmp_path, latest, new_install)
    docker_log = tmp_path / "docker.log"
    fake_docker = tmp_path / "docker"
    fake_docker.write_text(f'#!/bin/sh\necho "EGGIE_VERSION=$EGGIE_VERSION $*" >> "{docker_log}"\nexit {pull_code}\n')
    fake_docker.chmod(0o755)
    script = (GET.read_text().replace("/opt/eggie", str(root))
              .replace("/usr/bin/docker", str(fake_docker)))
    unreachable = (f'*/raw/{unreachable_release}/runtime/release.json) exit 22 ;;\n'
                   if unreachable_release else '')
    curl = ('for last; do :; done\n'
            'case "$last" in\n'
            + unreachable +
            '*/release.json) echo \'{"api": 1}\' ;;\n'
            f'*) cp "{tar_path}" "$4" ;;\n'
            'esac\n')
    environ = _bin(tmp_path, dpkg="exit 0\n", curl=curl,
                   git=_git_listing(tmp_path, tags or [latest]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE", "EGGIE_RUNTIME_URL"):
        environ.pop(name, None)
    environ["EGGIE_RUNTIME_API"] = "1"
    if update:
        environ["EGGIE_RUNTIME_UPDATE"] = "1"
    environ.update(env)
    result = subprocess.run(["bash", "-c", script], env=environ,
                            capture_output=True, text=True)
    docker = docker_log.read_text() if docker_log.exists() else ""
    return result, root, docker


def test_an_update_to_the_ref_already_installed_changes_nothing(tmp_path):
    result, root, docker = _update_run(tmp_path, installed="runtime-v0.2.0", latest="runtime-v0.2.0")
    assert result.returncode == 0, result.stderr
    assert (root / "runtime" / "keep-me").exists()
    assert "install.sh" not in result.stdout
    assert docker == ""


def _branch_update(tmp_path, *, update=True, head_api=1, built_api=1, install_code=0, remote=BOTH_NEW, **env):
    """An update of a VM on dev that runs OLD's build. dev's head is one commit
    ahead of NEW, the commit the newest images were built from."""
    root = tmp_path / "opt-eggie"
    (root / "runtime" / "install").mkdir(parents=True)
    (root / "runtime" / "install" / "install.sh").write_text(
        f'echo "old install.sh $*"\necho "$1" > "{root}/runtime.version"\n')
    (root / "runtime.version").write_text("dev\n")
    (root / "runtime.build").write_text(build_line(OLD))

    def install_sh(name):
        return (f'echo "install.sh of {name}: $*"\nrm -f "{root}/runtime.version"\n'
                f'[ {install_code} = 0 ] || exit {install_code}\necho "$1" > "{root}/runtime.version"\n')
    head = _archive(tmp_path, "dev", install_sh("head"), api=head_api)
    built = _archive(tmp_path, NEW, install_sh("built"), api=built_api)
    fake_docker = tmp_path / "docker"
    fake_docker.write_text("#!/bin/sh\nexit 0\n")
    fake_docker.chmod(0o755)
    ghcr(tmp_path, remote=remote, other_urls=(
        f'case "$*" in */archive/{NEW}.tar.gz*) cp "{built}" "$4" ;; *) cp "{head}" "$4" ;; esac'))
    environ = _bin(tmp_path, dpkg="exit 0\n", git=_git_listing(tmp_path, ["runtime-v0.1.0"]))
    for name in ("EGGIE_RUNTIME_REPAIR", "EGGIE_RUNTIME_URL", "EGGIE_IMAGE_VERSION"):
        environ.pop(name, None)
    environ.update({"EGGIE_RUNTIME_REF": "dev", "EGGIE_RUNTIME_API": "1",
                    "EGGIE_RUNTIME_UPDATE": "1" if update else "", **env})
    script = (GET.read_text().replace("/opt/eggie", str(root))
              .replace("/usr/bin/docker", str(fake_docker)))
    return subprocess.run(["bash", "-c", script], env=environ, capture_output=True, text=True), root


def test_a_branch_is_installed_at_the_commit_its_images_were_built_from(tmp_path):
    result, root = _branch_update(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "install.sh of built: dev" in result.stdout
    assert "of head" not in result.stdout
    assert (root / "runtime.version").read_text().strip() == "dev"
    assert (root / "runtime.build").read_text() == build_line(NEW)


def test_a_branch_whose_images_name_no_commit_is_installed_at_its_head(tmp_path):
    result, root = _branch_update(tmp_path, remote={"eggie-api:dev": None, "eggie-web:dev": None})
    assert result.returncode == 0, result.stderr
    assert "install.sh of head: dev" in result.stdout
    assert (root / "runtime.build").read_text() == build_line(None)


def test_a_failed_branch_update_is_not_recorded_so_it_is_tried_again(tmp_path):
    result, root = _branch_update(tmp_path, install_code=3)
    assert result.returncode == 3
    assert "old install.sh dev" in result.stdout
    assert (root / "runtime.build").read_text() == build_line(OLD)


def test_a_branch_update_stops_at_an_api_the_host_does_not_accept(tmp_path):
    result, root = _branch_update(tmp_path, built_api=2)
    assert result.returncode != 0
    assert "speaks API 2" in result.stderr
    assert "install.sh" not in result.stdout
    assert (root / "runtime.version").read_text().strip() == "dev"


def test_a_branch_named_by_hand_is_installed_whatever_api_it_speaks(tmp_path):
    result, root = _branch_update(tmp_path, update=False, built_api=2)
    assert result.returncode == 0, result.stderr
    assert (root / "runtime.build").read_text() == build_line(NEW)


def test_leaving_a_branch_for_a_release_forgets_its_build(tmp_path):
    (tmp_path / "opt-eggie").mkdir()
    (tmp_path / "opt-eggie" / "runtime.build").write_text(build_line(OLD))
    result = _run_main(tmp_path, tmp_path / "opt-eggie")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "opt-eggie" / "runtime.build").exists()


BY_APP = "runtime.by-app"


def _to_dev(tmp_path, **kw):
    """An app moving a VM from a release to dev. The named image version keeps
    ghcr out of it: dev is installed at its head."""
    return _update_run(tmp_path, latest="dev", EGGIE_RUNTIME_REF="dev", EGGIE_RUNTIME_BY_APP="1",
                       EGGIE_IMAGE_VERSION="0.1.0", **kw)


def test_a_vm_an_app_moved_to_a_branch_says_so(tmp_path):
    result, root, _ = _to_dev(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (root / "runtime.version").read_text().strip() == "dev"
    assert (root / BY_APP).read_text().strip() == "dev"


@pytest.mark.parametrize(("how", "kept"), [
    (dict(update=True), True),                              # the boot update
    (dict(update=False), False),                            # the documented command
    (dict(update=False, EGGIE_RUNTIME_REPAIR="1", EGGIE_RUNTIME_REF=""), True),
])
def test_only_a_person_naming_the_branch_takes_the_vm_over_from_the_app(tmp_path, how, kept):
    (tmp_path / "opt-eggie").mkdir()
    (tmp_path / "opt-eggie" / BY_APP).write_text("dev\n")
    result, root = _branch_update(tmp_path, **how)
    assert result.returncode == 0, result.stderr
    assert (root / BY_APP).exists() is kept


@pytest.mark.parametrize(("install_code", "kept"), [(0, False), (3, True)])
def test_a_vm_back_on_a_release_is_no_longer_the_apps_and_a_failed_return_is_owed(
        tmp_path, install_code, kept):
    (tmp_path / "opt-eggie").mkdir()
    (tmp_path / "opt-eggie" / BY_APP).write_text("dev\n")
    result, root, _ = _update_run(tmp_path, installed="dev", install_code=install_code)
    assert result.returncode == install_code, result.stderr
    assert (root / "runtime.version").read_text().strip() == ("dev" if kept else "runtime-v0.2.0")
    assert (root / BY_APP).exists() is kept


@pytest.mark.parametrize("failure", [dict(pull_code=1), dict(install_code=3)])
def test_a_failed_move_keeps_the_address_the_vm_updates_from(tmp_path, failure):
    # A release left pointing at dev's get.sh would run it at every boot.
    (tmp_path / "opt-eggie").mkdir()
    before = "EGGIE_RUNTIME_URL=https://main.invalid/get.sh\nEGGIE_RUNTIME_REPO=https://main.invalid\n"
    (tmp_path / "opt-eggie" / "runtime.env").write_text(before)
    result, root, _ = _to_dev(tmp_path, EGGIE_RUNTIME_URL="https://dev.invalid/get.sh", **failure)
    assert result.returncode != 0
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.1.0"
    assert (root / "runtime.env").read_text() == before


@pytest.mark.parametrize(("installed", "seen", "ref"), [
    ("runtime-v0.1.0", "dev", "dev"),     # the public app took the VM back meanwhile
    ("dev", "runtime-v0.1.0", ""),        # a candidate moved it meanwhile
])
def test_an_updater_that_waited_while_an_app_moved_the_vm_does_not_undo_it(
        tmp_path, installed, seen, ref):
    result, root, docker = _update_run(tmp_path, installed=installed, EGGIE_RUNTIME_FROM=seen,
                                       EGGIE_RUNTIME_REF=ref)
    assert result.returncode == 0, result.stderr
    assert (root / "runtime.version").read_text().strip() == installed
    assert "install.sh" not in result.stdout and docker == ""


def test_an_updater_still_updates_the_runtime_it_saw(tmp_path):
    result, root, _ = _update_run(tmp_path, EGGIE_RUNTIME_FROM="runtime-v0.1.0")
    assert result.returncode == 0, result.stderr
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.2.0"


def test_a_candidate_repairing_a_branch_a_person_chose_does_not_claim_it(tmp_path):
    # Cut short, the VM has no marker, so the app names its branch as for a new one.
    result, root, _ = _to_dev(tmp_path, installed="dev", interrupted=True, update=False)
    assert result.returncode == 0, result.stderr
    assert (root / "runtime.version").read_text().strip() == "dev"
    assert not (root / BY_APP).exists()


def test_a_finished_move_records_the_address_it_came_from(tmp_path):
    (tmp_path / "opt-eggie").mkdir()
    (tmp_path / "opt-eggie" / "runtime.env").write_text("EGGIE_RUNTIME_URL=https://main.invalid/get.sh\n")
    result, root, _ = _to_dev(tmp_path, EGGIE_RUNTIME_URL="https://dev.invalid/get.sh")
    assert result.returncode == 0, result.stderr
    assert "EGGIE_RUNTIME_URL=https://dev.invalid/get.sh\n" in (root / "runtime.env").read_text()


def test_an_update_naming_the_installed_release_still_changes_nothing(tmp_path):
    result, root, docker = _update_run(
        tmp_path, installed="runtime-v0.2.0", latest="runtime-v0.2.0",
        EGGIE_RUNTIME_REF="runtime-v0.2.0")
    assert result.returncode == 0, result.stderr
    assert (root / "runtime" / "keep-me").exists()
    assert "install.sh" not in result.stdout
    assert docker == ""


def test_an_update_never_moves_to_an_older_release_than_the_installed_one(tmp_path):
    # One failed fetch of the newest release.json makes resolve_ref settle on an older tag.
    result, root, docker = _update_run(
        tmp_path, installed="runtime-v0.3.0", latest="runtime-v0.2.0",
        tags=["runtime-v0.3.0", "runtime-v0.2.0"], unreachable_release="runtime-v0.3.0")
    assert result.returncode == 0, result.stderr
    assert "runtime-v0.3.0 is newer than runtime-v0.2.0" in result.stderr
    assert (root / "runtime" / "keep-me").exists()
    assert "install.sh" not in result.stdout
    assert docker == ""
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.3.0"


def test_an_update_pulls_the_new_images_before_touching_the_installed_runtime(tmp_path):
    result, root, docker = _update_run(tmp_path, pull_code=1)
    assert result.returncode != 0
    assert "pull" in docker and "stack.next.yml" in docker and "--profile tunnel" in docker
    assert (root / "runtime" / "keep-me").exists(), "a failed pull must leave the runtime alone"
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.1.0"
    assert not (root / "stack.next.yml").exists()


def test_an_update_stages_the_images_of_the_release_it_installs(tmp_path):
    # .env still names the installed release; the staged pull must not fetch those.
    result, _, docker = _update_run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "EGGIE_VERSION=0.2.0 compose -f" in docker


def test_an_update_records_which_release_it_can_go_back_to(tmp_path):
    result, root, _ = _update_run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "prev=runtime-v0.1.0" in result.stdout, "recorded before install.sh runs"
    assert not (root / "runtime.prev.version").exists()


def test_an_update_killed_before_its_marker_goes_back_then_updates_again(tmp_path):
    result, root, _ = _update_run(tmp_path, interrupted=True)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "old install.sh runtime-v0.1.0" in out
    assert out.index("old install.sh runtime-v0.1.0") < out.index("new install.sh runtime-v0.2.0")
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.2.0"
    assert not (root / "runtime" / "half-installed").exists()
    assert not (root / "runtime.prev").exists()
    assert not (root / "runtime.prev.version").exists()


def test_a_successful_update_replaces_the_runtime_and_drops_the_previous_one(tmp_path):
    result, root, _ = _update_run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "new install.sh runtime-v0.2.0" in result.stdout
    assert not (root / "runtime" / "keep-me").exists()
    assert not (root / "runtime.prev").exists()
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.2.0"
    for kept in ("api.token", "state.db", "host.json"):
        assert (root / kept).read_text() == kept, f"an update must not touch {kept}"
    assert (root / "projects" / "app").is_dir()


def test_a_failed_install_rolls_back_to_the_previous_runtime(tmp_path):
    result, root, _ = _update_run(tmp_path, install_code=3)
    assert result.returncode == 3, "get.sh exits with install.sh's own code"
    assert "old install.sh runtime-v0.1.0" in result.stdout
    assert (root / "runtime" / "keep-me").exists()
    assert (root / "runtime.version").read_text().strip() == "runtime-v0.1.0"
    assert not (root / "runtime.prev").exists()


def test_a_failed_rollback_says_so(tmp_path):
    result, root, _ = _update_run(tmp_path, install_code=1, old_install_code=1)
    assert result.returncode == 1
    assert "reinstalling Eggie runtime runtime-v0.1.0 failed too" in result.stderr


def test_a_runtime_left_only_as_runtime_prev_by_a_crash_is_restored(tmp_path):
    result, root, _ = _update_run(tmp_path, installed="runtime-v0.2.0", latest="runtime-v0.2.0",
                                  crashed_mid_swap=True)
    assert result.returncode == 0, result.stderr
    assert (root / "runtime" / "keep-me").exists()
    assert not (root / "runtime.prev").exists()


def test_runtime_env_values_are_quoted_so_sourcing_never_runs_them(tmp_path):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    script = GET.read_text().replace("/opt/eggie", str(root))
    tar_path = _archive_with_install_sh(tmp_path, "runtime-v0.1.0", "#!/usr/bin/env bash\n")
    environ = _bin(tmp_path, dpkg="exit 0\n", curl=f"cp '{tar_path}' \"$4\"\n",
                   git=_git_listing(tmp_path, ["runtime-v0.1.0"]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR",
                 "EGGIE_RUNTIME_API", "EGGIE_RUNTIME_UPDATE"):
        environ.pop(name, None)
    marker = tmp_path / "ran"
    environ["EGGIE_RUNTIME_URL"] = f"https://x.invalid/get.sh$(touch {marker})"
    result = subprocess.run(["bash", "-c", script], env=environ, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    sourced = subprocess.run(
        ["bash", "-c", f'source "{root}/runtime.env" && printf %s "$EGGIE_RUNTIME_URL"'],
        capture_output=True, text=True)
    assert not marker.exists()
    assert sourced.stdout == environ["EGGIE_RUNTIME_URL"]


def test_every_install_records_where_the_runtime_came_from(tmp_path):
    result, root, _ = _update_run(tmp_path, update=False)
    assert result.returncode == 0, result.stderr
    env = (root / "runtime.env").read_text()
    assert "EGGIE_RUNTIME_REPO=https://github.com/eggie-io/eggie\n" in env
    assert ("EGGIE_RUNTIME_URL=https://github.com/eggie-io/eggie"
            "/raw/main/runtime/install/get.sh\n") in env


def test_get_sh_holds_the_update_lock():
    assert "flock" in GET.read_text() and "/opt/eggie/update.lock" in GET.read_text()


def _run_main(tmp_path, root, **env):
    # The whole script with /opt/eggie pointed at a temp root, a fake install.sh
    # that only echoes, and no network: enough to see what main() writes.
    ref = "runtime-v0.1.0"
    tar_path = _archive_with_install_sh(
        tmp_path, ref, '#!/usr/bin/env bash\necho "install.sh args: $*"\n')
    environ = _bin(tmp_path, dpkg="exit 0\n", curl=f"cp '{tar_path}' \"$4\"\n",
                   git=_git_listing(tmp_path, [ref]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR", "EGGIE_RUNTIME_API",
                 "EGGIE_RUNTIME_UPDATE", "EGGIE_SITE_HOST", "EGGIE_SITE_DOMAIN",
                 "EGGIE_CLOUD_URL", "EGGIE_WEB_URL"):
        environ.pop(name, None)
    environ.update(env)
    script = GET.read_text().replace("/opt/eggie", str(root))
    return subprocess.run(["bash", "-c", script], env=environ,
                          capture_output=True, text=True)


def test_both_site_names_are_written_to_site_env(tmp_path):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    result = _run_main(tmp_path, root, EGGIE_SITE_HOST="foo.eggie.io",
                       EGGIE_SITE_DOMAIN="foo.eggie.space")
    assert result.returncode == 0, result.stderr
    assert (root / "site.env").read_text() == (
        "EGGIE_SITE_HOST=foo.eggie.io\nEGGIE_SITE_DOMAIN=foo.eggie.space\n")


def test_one_site_name_without_the_other_is_refused_before_installing(tmp_path):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    result = _run_main(tmp_path, root, EGGIE_SITE_HOST="foo.eggie.io")
    assert result.returncode != 0
    assert "EGGIE_SITE_HOST and EGGIE_SITE_DOMAIN" in result.stderr
    assert not (root / "site.env").exists()
    assert "install.sh args" not in result.stdout


@pytest.mark.parametrize("bad", ["https://foo.eggie.io", "foo.eggie.io:443",
                                 "Foo.Eggie.IO", "foo eggie io", "foo"])
def test_site_names_must_be_bare_lowercase_hostnames(tmp_path, bad):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    result = _run_main(tmp_path, root, EGGIE_SITE_HOST=bad,
                       EGGIE_SITE_DOMAIN="foo.eggie.space")
    assert result.returncode != 0
    assert "bare hostnames" in result.stderr
    assert not (root / "site.env").exists()


def test_a_run_without_site_variables_keeps_an_existing_site_env(tmp_path):
    # The boot update and a plain repair run get.sh with no site variables.
    root = tmp_path / "opt-eggie"
    root.mkdir()
    (root / "site.env").write_text("EGGIE_SITE_HOST=foo.eggie.io\nEGGIE_SITE_DOMAIN=foo.eggie.space\n")
    result = _run_main(tmp_path, root)
    assert result.returncode == 0, result.stderr
    assert (root / "site.env").read_text() == (
        "EGGIE_SITE_HOST=foo.eggie.io\nEGGIE_SITE_DOMAIN=foo.eggie.space\n")


def test_the_service_urls_are_written_to_site_env(tmp_path):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    result = _run_main(tmp_path, root, EGGIE_SITE_HOST="foo.eggie.io",
                       EGGIE_SITE_DOMAIN="foo.eggie.space",
                       EGGIE_CLOUD_URL="https://service.example.com/api",
                       EGGIE_WEB_URL="https://service.example.com")
    assert result.returncode == 0, result.stderr
    assert (root / "site.env").read_text() == (
        "EGGIE_SITE_HOST=foo.eggie.io\nEGGIE_SITE_DOMAIN=foo.eggie.space\n"
        "EGGIE_CLOUD_URL=https://service.example.com/api\n"
        "EGGIE_WEB_URL=https://service.example.com\n")


@pytest.mark.parametrize("bad", ["http://service.example.com/api", "service.example.com",
                                 "https://service.example.com/api?x=1",
                                 "https://service.example.com/a b", "https://a.io/'$(id)'"])
def test_a_service_url_that_is_not_plain_https_is_refused_before_installing(tmp_path, bad):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    result = _run_main(tmp_path, root, EGGIE_SITE_HOST="foo.eggie.io",
                       EGGIE_SITE_DOMAIN="foo.eggie.space", EGGIE_CLOUD_URL=bad)
    assert result.returncode != 0
    assert "EGGIE_CLOUD_URL must be an https URL" in result.stderr
    assert not (root / "site.env").exists()
    assert "install.sh args" not in result.stdout


def _failed_install(tmp_path, *, blocked: dict, install_code=1, status="000"):
    """An install.sh that fails, with curl failing for each host in `blocked` (host -> curl code)
    after printing `status`, the HTTP status it got."""
    ref = "runtime-v0.1.0"
    tar_path = _archive_with_install_sh(
        tmp_path, ref, f'#!/usr/bin/env bash\necho "E: broken" >&2\nexit {install_code}\n')
    cases = "".join(f"*://{host}*) printf {status}; exit {code} ;;\n" for host, code in blocked.items())
    curl = ('for a in "$@"; do case "$a" in\n'
            f'*/archive/*) cp "{tar_path}" "$4"; exit 0 ;;\n{cases}esac; done\n')
    environ = _bin(tmp_path, dpkg="exit 0\n", curl=curl, git=_git_listing(tmp_path, [ref]))
    for name in ("EGGIE_RUNTIME_REF", "EGGIE_RUNTIME_REPAIR", "EGGIE_RUNTIME_API",
                 "EGGIE_RUNTIME_UPDATE", "EGGIE_SITE_HOST", "EGGIE_SITE_DOMAIN"):
        environ.pop(name, None)
    root = tmp_path / "opt-eggie"
    root.mkdir()
    script = GET.read_text().replace("/opt/eggie", str(root))
    return subprocess.run(["bash", "-c", script], env=environ, capture_output=True, text=True)


def test_a_failed_install_names_only_the_sites_it_cannot_reach(tmp_path):
    result = _failed_install(tmp_path, blocked={
        "ghcr.io": 60, "deb.nodesource.com": 6, "cli.github.com": 6})
    assert result.returncode == constants.BOOTSTRAP_NETWORK_EXIT
    assert "E: broken" in result.stderr
    # Last, where the event and the update's status line look for the cause.
    assert result.stderr.splitlines()[-1] == (
        "could not reach ghcr.io (certificate not trusted); "
        "cli.github.com, deb.nodesource.com (name not found)")


def test_a_failed_install_with_every_site_reachable_keeps_its_own_code(tmp_path):
    result = _failed_install(tmp_path, blocked={}, install_code=3)
    assert result.returncode == 3
    assert "could not reach" not in result.stderr


def test_a_site_that_answers_too_slowly_is_not_called_blocked(tmp_path):
    result = _failed_install(tmp_path, blocked={"github.com": 28}, status="200")
    assert result.returncode == 1
    assert "could not reach" not in result.stderr


def test_a_machine_with_no_network_fits_the_updates_status_line(tmp_path):
    # update-now.sh keeps 300 characters.
    result = _failed_install(tmp_path, blocked={"": 6})
    line = result.stderr.splitlines()[-1]
    assert line.endswith("(name not found)") and len(line) <= 300


def test_without_curl_no_site_is_blamed(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = subprocess.run(
        ["/bin/bash", "-c", f'source "{GET}" && PATH="{empty}" && unreachable_sites'],
        capture_output=True, text=True)
    assert (result.returncode, result.stdout) == (0, "")


def test_a_run_that_fails_before_the_update_lock_leaves_the_other_runs_stack_alone(tmp_path):
    root = tmp_path / "opt-eggie"
    root.mkdir()
    (root / "stack.next.yml").write_text("theirs")
    environ = _bin(tmp_path, dpkg="exit 0\n", curl="exit 0\n", flock="exit 1\n")
    script = GET.read_text().replace("/opt/eggie", str(root))
    result = subprocess.run(["bash", "-c", script], env=environ, capture_output=True, text=True)
    assert result.returncode != 0
    assert (root / "stack.next.yml").read_text() == "theirs"
