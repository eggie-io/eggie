"""The runtime release workflow's one ordering rule: images before the tag.
And what the dev channel and the candidates cannot do without."""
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


def test_every_dev_build_names_its_commit():
    # A VM on the channel installs that commit's scripts (branch-images.sh);
    # without it, dev's head, which can be ahead of the images.
    workflow = yaml.safe_load(DEV.read_text())
    runs = [step.get("run", "") for job in workflow["jobs"].values() for step in job["steps"]]
    assert any('build.sh --push --tag dev --revision "$GITHUB_SHA"' in run for run in runs)
    build = BUILD.read_text()
    assert '--annotation "index:org.opencontainers.image.revision=$revision"' in build


def test_a_workflow_called_for_a_release_gets_the_signing_secrets():
    # GitHub hands the called workflow empty strings, not an error, without it.
    jobs = yaml.safe_load((WORKFLOWS / "release-candidate.yml").read_text())["jobs"].values()
    calls = [job for job in jobs if "release-app.yml" in job.get("uses", "")]
    assert calls and all(job.get("secrets") == "inherit" for job in calls)


def test_the_candidate_button_allows_every_permission_the_called_workflow_asks_for():
    # GitHub refuses the whole run otherwise, even for a job that is skipped.
    caller = yaml.safe_load((WORKFLOWS / "release-candidate.yml").read_text())["jobs"]["candidate"]
    called = yaml.safe_load((WORKFLOWS / "release-app.yml").read_text())
    rank = {"none": 0, "read": 1, "write": 2}
    asked = [called["permissions"]] + [job.get("permissions", {}) for job in called["jobs"].values()]
    assert any(asked)
    for permissions in asked:
        for scope, level in permissions.items():
            assert rank[level] <= rank[caller["permissions"].get(scope, "none")], scope
