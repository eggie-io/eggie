"""branch-images.sh: whether a VM on a branch (the dev channel) has newer
images waiting on ghcr than the ones it runs."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "runtime" / "install" / "lib" / "branch-images.sh"
OLD, NEW = "sha256:" + "a" * 64, "sha256:" + "b" * 64
BOTH_NEW = {"eggie-api:dev": NEW, "eggie-web:dev": NEW}
BOTH_OLD = {"eggie-api:dev": OLD, "eggie-web:dev": OLD}


def ghcr_and_docker(tmp_path, *, remote=None, local=None, offline=False, other_urls="exit 2"):
    """A fake curl answering as ghcr and a fake docker holding `local`.

    remote / local: {"eggie-api:dev": digest}. other_urls: what curl does for
    anything that is not ghcr. Returns (bin dir for PATH, the fake docker).
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    served = tmp_path / "ghcr"
    served.mkdir(exist_ok=True)
    for image, digest in (remote or {}).items():
        (served / image).write_text(digest)
    held = tmp_path / "docker-images"
    held.mkdir(exist_ok=True)
    for image, digest in (local or {}).items():
        name = image.split(":")[0]
        (held / image).write_text(f"ghcr.io/eggie-io/{name}@{digest}\n")
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> '{tmp_path / 'curl.log'}'\n"
        'case "$*" in\n'
        f"  *'ghcr.io/token?'*) {'exit 7' if offline else 'echo {\\\"token\\\":\\\"fake\\\"}'} ;;\n"
        "  *'/manifests/'*)\n"
        '    for a; do case "$a" in https://*) url=$a ;; esac; done\n'
        '    tag=${url##*/manifests/}\n'
        '    name=${url#https://ghcr.io/v2/eggie-io/}; name=${name%%/*}\n'
        f"    [ -f '{served}'/\"$name:$tag\" ] || exit 22\n"
        f"    printf 'HTTP/2 200\\r\\ncontent-type: x\\r\\nDocker-Content-Digest: %s\\r\\n\\r\\n' \"$(cat '{served}'/\"$name:$tag\")\" ;;\n"
        f"  *) {other_urls} ;;\n"
        "esac\n")
    curl.chmod(0o755)
    docker = tmp_path / "fake-docker"
    docker.write_text(
        "#!/bin/sh\n"
        f"echo \"$*\" >> '{tmp_path / 'docker.log'}'\n"
        '[ "$1 $2" = "image inspect" ] || exit 9\n'
        'for last; do :; done\n'
        f"cat '{held}'/\"${{last#ghcr.io/eggie-io/}}\" 2>/dev/null\n")
    docker.chmod(0o755)
    return bin_dir, docker


def _run(tmp_path, ref="dev", *, running="dev", **fakes):
    bin_dir, docker = ghcr_and_docker(tmp_path, **fakes)
    env_file = tmp_path / ".env"
    if running is not None:
        env_file.write_text(f"EGGIE_DOCKER_GID=999\nEGGIE_VERSION={running}\n")
    script = tmp_path / "branch-images.sh"
    script.write_text(SCRIPT.read_text().replace("/usr/bin/docker", str(docker)))
    return subprocess.run(["bash", str(script), ref, str(env_file)],
                          env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
                          capture_output=True, text=True)


def _asked(tmp_path):
    log = tmp_path / "curl.log"
    return log.read_text() if log.exists() else ""


def test_branch_images_is_valid_bash():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_the_images_this_vm_runs_are_the_newest(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, local=BOTH_NEW)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "same"


def test_one_newer_image_on_ghcr_is_a_change(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, local={**BOTH_NEW, "eggie-web:dev": OLD})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "changed"


def test_an_image_that_is_not_here_yet_is_a_change(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, local={"eggie-api:dev": NEW})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "changed"


def test_a_branch_running_a_releases_images_follows_nothing_and_asks_nobody(tmp_path):
    # image-version.sh fell back to the newest release: there are no images
    # under the branch's name to follow.
    result = _run(tmp_path, "feature/x", running="0.3.4", remote=BOTH_NEW, local=BOTH_OLD)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert _asked(tmp_path) == ""


def test_a_vm_without_an_env_file_follows_nothing(tmp_path):
    result = _run(tmp_path, running=None, remote=BOTH_NEW)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_an_unreachable_ghcr_is_a_failure_not_an_answer(tmp_path):
    result = _run(tmp_path, remote=BOTH_NEW, local=BOTH_OLD, offline=True)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "could not ask ghcr.io" in result.stderr


def test_an_image_ghcr_no_longer_has_is_a_failure_not_a_change(tmp_path):
    result = _run(tmp_path, remote={"eggie-api:dev": NEW}, local=BOTH_OLD)
    assert result.returncode != 0
    assert result.stdout == ""
