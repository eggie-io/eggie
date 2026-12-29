"""branch-images.sh: whether a VM on a branch (the dev channel) has newer
images waiting on ghcr than the ones it runs."""
import hashlib
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "runtime" / "install" / "lib" / "branch-images.sh"
OLD, NEW = "a" * 40, "b" * 40
BOTH_NEW = {"eggie-api:dev": NEW, "eggie-web:dev": NEW}


def manifest(commit):
    """An index as buildx pushes it; `commit` None is one pushed by hand."""
    index = {"schemaVersion": 2, "manifests": [{"digest": "sha256:" + "c" * 64}]}
    if commit:
        index["annotations"] = {"org.opencontainers.image.revision": commit}
    return json.dumps(index, indent=2)


def build_line(api, web=None):
    """What runtime.build holds once the images of these commits are installed."""
    digests = [hashlib.sha256(manifest(c).encode()).hexdigest() for c in (api, web or api)]
    return f"dev {api or '-'} sha256:{digests[0]} sha256:{digests[1]}\n"


def ghcr(tmp_path, *, remote=None, offline=False, missing=404, other_urls="exit 2"):
    """A bin dir for PATH with a curl answering as ghcr, and a sleep that only
    notes it was called.

    remote: {"eggie-api:dev": the commit it was built from}. offline: True, or
    how many token requests fail before the network is up. missing: the
    status for a tag it does not have. other_urls: what curl does for anything
    that is not ghcr.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    served = tmp_path / "ghcr"
    served.mkdir(exist_ok=True)
    for image, commit in (remote or {}).items():
        (served / image).write_text(manifest(commit))
    down = tmp_path / "token-failures-left"
    down.write_text(str(10_000 if offline is True else int(offline)))
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> '{tmp_path / 'curl.log'}'\n"
        'case "$*" in\n'
        "  *'ghcr.io/token?'*)\n"
        f"    left=$(cat '{down}'); [ \"$left\" -eq 0 ] || {{ echo $((left - 1)) > '{down}'; exit 7; }}\n"
        "    echo '{\"token\":\"fake\"}' ;;\n"
        "  *'/manifests/'*)\n"
        '    while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; https://*) url=$1 ;; esac; shift; done\n'
        '    tag=${url##*/manifests/}\n'
        '    name=${url#https://ghcr.io/v2/eggie-io/}; name=${name%%/*}\n'
        f"    [ -f '{served}'/\"$name:$tag\" ] || {{ printf {missing}; exit 0; }}\n"
        f"    cp '{served}'/\"$name:$tag\" \"$out\"; printf 200 ;;\n"
        f"  *) {other_urls} ;;\n"
        "esac\n")
    curl.chmod(0o755)
    sleep = bin_dir / "sleep"
    sleep.write_text(f"#!/bin/sh\necho \"$*\" >> '{tmp_path / 'sleep.log'}'\n")
    sleep.chmod(0o755)
    return bin_dir


def _run(tmp_path, mode="check", ref="dev", *, running="dev", build=None, **fakes):
    bin_dir = ghcr(tmp_path, **fakes)
    if running is not None:
        (tmp_path / ".env").write_text(f"EGGIE_DOCKER_GID=999\nEGGIE_VERSION={running}\n")
    if build is not None:
        (tmp_path / "runtime.build").write_text(build)
    return subprocess.run(["bash", str(SCRIPT), mode, ref, str(tmp_path)],
                          env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
                          capture_output=True, text=True)


def _asked(tmp_path):
    log = tmp_path / "curl.log"
    return log.read_text() if log.exists() else ""


def test_the_installed_build_is_the_newest(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, build=build_line(NEW))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "same"


def test_a_newer_pair_on_ghcr_is_a_change(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, build=build_line(OLD))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "changed"


def test_a_vm_that_never_finished_installing_a_build_has_one_waiting(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "changed"


def test_a_broken_ghcr_is_not_a_branch_without_images(tmp_path):
    result = _run(tmp_path, "build", remote=BOTH_NEW, missing=503)
    assert result.returncode == 0, result.stderr
    result = _run(tmp_path, "build", ref="gone", remote=BOTH_NEW, missing=503)
    assert result.returncode != 0
    assert "could not ask ghcr.io" in result.stderr


def test_half_a_pushed_pair_is_not_a_change_yet(tmp_path):
    result = _run(tmp_path, remote={"eggie-api:dev": NEW, "eggie-web:dev": OLD}, build=build_line(OLD))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "pushing"


def test_images_pushed_by_hand_are_followed_too(tmp_path):
    # They name no commit; their digests still tell them from the installed ones.
    remote = {"eggie-api:dev": None, "eggie-web:dev": None}
    assert _run(tmp_path, remote=remote, build=build_line(OLD)).stdout.strip() == "changed"
    assert _run(tmp_path, remote=remote, build=build_line(None)).stdout.strip() == "same"


def test_the_build_names_the_commit_and_both_digests(tmp_path):
    result = _run(tmp_path, "build", remote=BOTH_NEW)
    assert result.returncode == 0, result.stderr
    assert result.stdout == build_line(NEW)


def test_a_branch_without_a_pair_of_images_has_no_build(tmp_path):
    result = _run(tmp_path, "build", remote={"eggie-api:dev": NEW})
    assert (result.returncode, result.stdout) == (0, "")


def test_a_branch_running_a_releases_images_follows_nothing_and_asks_nobody(tmp_path):
    # image-version.sh fell back to the newest release: there are no images
    # under the branch's name to follow.
    result = _run(tmp_path, ref="try-x", running="0.3.4", remote=BOTH_NEW)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert _asked(tmp_path) == ""


def test_an_unreachable_ghcr_is_a_failure_not_an_answer(tmp_path):
    for mode in ("check", "build"):
        result = _run(tmp_path, mode, remote=BOTH_NEW, build=build_line(OLD), offline=True)
        assert result.returncode != 0
        assert result.stdout == ""
        assert "could not ask ghcr.io" in result.stderr


def test_a_local_build_ghcr_never_heard_of_follows_nothing(tmp_path):
    # scripts/dev.sh runs such a VM; a failure here would be retried at every boot.
    result = _run(tmp_path, ref="local", running="local", remote=BOTH_NEW)
    assert (result.returncode, result.stdout) == (0, "")


def test_an_image_ghcr_no_longer_has_is_a_failure_not_a_change(tmp_path):
    result = _run(tmp_path, remote={"eggie-api:dev": NEW}, build=build_line(OLD))
    assert result.returncode != 0
    assert result.stdout == ""
