"""The runtime release workflow's one ordering rule: images before the tag.
And the dev channel's: built from dev only, each build with its own digest."""
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "release-runtime.yml"
DEV = WORKFLOWS / "dev-runtime.yml"
BUILD = Path(__file__).resolve().parents[1] / "packaging" / "images" / "build.sh"


def _steps() -> list[str]:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return [step.get("run", "") for job in jobs.values() for step in job["steps"]]


def test_the_tag_is_pushed_only_after_the_images_are():
    # VMs install a runtime-v* tag the moment they see it; a tag whose images
    # are not on ghcr yet fails every update that starts in between.
    runs = _steps()
    build = next(i for i, run in enumerate(runs) if "packaging/images/build.sh --push" in run)
    tag = next(i for i, run in enumerate(runs) if 'git push origin "runtime-v' in run)
    assert build < tag


def test_the_images_are_built_with_the_released_version():
    assert any('build.sh --push --version "$VERSION"' in run for run in _steps())


def test_the_dev_channel_is_built_on_every_runtime_change_to_dev_and_nowhere_else():
    workflow = yaml.safe_load(DEV.read_text())
    # PyYAML reads the key `on` as True.
    push = workflow[True]["push"]
    assert push["branches"] == ["dev"]
    assert "runtime/**" in push["paths"] and "packaging/images/**" in push["paths"]
    (job,) = workflow["jobs"].values()
    guard = job["steps"][0]
    assert guard["if"] == "github.ref != 'refs/heads/dev'" and "exit 1" in guard["run"]


def test_a_dev_build_never_makes_a_release():
    text = DEV.read_text()
    assert "--version" not in text and "git tag" not in text and "gh release" not in text
    assert "contents: read" in text


def test_every_dev_build_gets_its_own_digest():
    # A VM on the channel compares digests (branch-images.sh). Layers alone
    # would not move for a commit that only touches the install scripts.
    workflow = yaml.safe_load(DEV.read_text())
    runs = [step.get("run", "") for job in workflow["jobs"].values() for step in job["steps"]]
    assert any('build.sh --push --tag dev --revision "$GITHUB_SHA"' in run for run in runs)
    build = BUILD.read_text()
    assert '--label "org.opencontainers.image.revision=$revision"' in build


def test_ci_runs_on_dev_as_it_does_on_main():
    ci = yaml.safe_load((WORKFLOWS / "ci.yml").read_text())
    assert ci[True]["push"]["branches"] == ["main", "dev"]
    assert "pull_request" in ci[True]
