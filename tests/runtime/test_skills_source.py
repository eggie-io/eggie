"""skills-source.sh: a release installs the eggie-skills commit frozen into
its api image; anything without that label installs the newest."""
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "runtime" / "install" / "lib" / "skills-source.sh"
INSTALL = ROOT / "runtime" / "install" / "install.sh"
BUILD = ROOT / "packaging" / "images" / "build.sh"
RELEASE = ROOT / ".github" / "workflows" / "release-runtime.yml"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _source(tmp_path, label, *, code=0):
    docker = tmp_path / "docker"
    docker.write_text(f"#!/bin/sh\necho \"$*\" > '{tmp_path / 'docker.log'}'\n"
                      f"printf '%s\\n' '{label}'\nexit {code}\n")
    docker.chmod(0o755)
    script = tmp_path / "skills-source.sh"
    script.write_text(SCRIPT.read_text().replace("/usr/bin/docker", str(docker)))
    result = subprocess.run(["bash", str(script), "eggie-io/eggie-skills",
                             "ghcr.io/eggie-io/eggie-api:0.4.0"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_a_release_installs_the_commit_its_api_image_names(tmp_path):
    assert _source(tmp_path, COMMIT) == f"eggie-io/eggie-skills#{COMMIT}"
    asked = (tmp_path / "docker.log").read_text()
    assert "image inspect" in asked and "io.eggie.skills" in asked
    assert asked.strip().endswith("ghcr.io/eggie-io/eggie-api:0.4.0")


def test_an_image_without_the_label_installs_the_newest(tmp_path):
    assert _source(tmp_path, "") == "eggie-io/eggie-skills"


def test_an_image_docker_does_not_have_installs_the_newest(tmp_path):
    assert _source(tmp_path, "", code=1) == "eggie-io/eggie-skills"


def test_only_a_full_commit_is_a_pin(tmp_path):
    # It ends up in a command line as part of the source; a branch name there
    # would also move under the release.
    for label in ("main", COMMIT[:12], f"{COMMIT} --yes", "<no value>"):
        assert _source(tmp_path, label) == "eggie-io/eggie-skills"


def test_install_sh_asks_for_the_pin_unless_the_source_was_given():
    script = INSTALL.read_text()
    pin = script.index('lib/skills-source.sh" "$SKILLS_SOURCE"')
    assert script.rindex('if [[ -z "${EGGIE_SKILLS_SOURCE:-}" ]]; then', 0, pin) > 0
    # After the images are pulled, before the first account's skills.
    assert script.index("--profile tunnel pull") < pin < script.index('lib/install-skills.sh" "$name"')
    assert "> /opt/eggie/skills.source" in script


def test_the_release_freezes_the_skills_before_it_builds_the_images():
    steps = yaml.safe_load(RELEASE.read_text())["jobs"]["release"]["steps"]
    runs = [step.get("run", "") for step in steps]
    freeze = next(i for i, run in enumerate(runs) if "eggie-io/eggie-skills refs/heads/main" in run)
    build = next(i for i, run in enumerate(runs) if "packaging/images/build.sh --push" in run)
    assert freeze < build
    assert '--skills "${{ steps.skills.outputs.commit }}"' in runs[build]
    # Nothing but a full commit is ever handed on.
    assert re.search(r'\[\[ ! "\$commit" =~ \^\[0-9a-f\]\{40\}\$ \]\]', runs[freeze])


def test_build_sh_labels_the_api_image_and_refuses_a_loose_pin(tmp_path):
    assert 'api_args+=(--label "io.eggie.skills=$skills")' in BUILD.read_text()
    result = subprocess.run(["bash", str(BUILD), "--skills", "main"], capture_output=True, text=True)
    assert result.returncode == 2
    assert "full eggie-skills commit" in result.stderr
