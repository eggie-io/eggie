"""What the Release app workflow agrees to build, and the candidate stamp."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "app_release.py"
WORKFLOWS = ROOT / ".github" / "workflows"
MAIN, DEV = "refs/heads/main", "refs/heads/dev"


def _module():
    spec = importlib.util.spec_from_file_location("app_release", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


release = _module()
TAGS = ["app-v0.3.4", "app-v0.3.5", "app-v0.3.10-rc.1"]


def _plan(kind, ref, *, requested="", pyproject="0.3.6", constant=None, tags=TAGS):
    return release.plan(kind=kind, ref=ref, requested=requested, pyproject=pyproject,
                        constant=pyproject if constant is None else constant, tags=list(tags))


def test_a_public_release_is_the_typed_version_on_main():
    plan = _plan("public", MAIN, requested="0.3.6")
    assert (plan.version, plan.candidate, plan.name, plan.tag) == ("0.3.6", "", "0.3.6", "app-v0.3.6")


@pytest.mark.parametrize(
    ("kwargs", "says"),
    [
        ({"ref": DEV, "requested": "0.3.6"}, "made on main"),
        ({"ref": MAIN}, "typed in"),
        ({"ref": MAIN, "requested": "0.3.7"}, "bump both to 0.3.7"),
        ({"ref": MAIN, "requested": "v0.3.6"}, "must be X.Y.Z"),
        ({"ref": MAIN, "requested": "0.3.6", "constant": "0.3.5"}, "must be the same"),
        ({"ref": MAIN, "requested": "0.3.5", "pyproject": "0.3.5"}, "already exists"),
        ({"ref": MAIN, "requested": "0.3.3", "pyproject": "0.3.3"}, "not newer than app-v0.3.5"),
        ({"ref": MAIN, "requested": "0.3.6-rc.1", "pyproject": "0.3.6-rc.1"}, "must be the same X.Y.Z"),
    ],
)
def test_a_public_release_is_refused(kwargs, says):
    ref = kwargs.pop("ref")
    with pytest.raises(release.Refused, match=says):
        _plan("public", ref, **kwargs)


def test_the_first_candidate_of_the_version_in_the_code():
    plan = _plan("candidate", DEV)
    assert (plan.version, plan.candidate, plan.name, plan.tag) == \
        ("0.3.6", "rc.1", "0.3.6-rc.1", "app-v0.3.6-rc.1")


def test_the_next_candidate_counts_by_number_and_only_its_own_version():
    tags = [*TAGS, "app-v0.3.6-rc.1", "app-v0.3.6-rc.2", "app-v0.3.6-rc.10", "app-v0.3.6-rc.x",
            "app-v0.3.60-rc.40", "runtime-v0.3.6-rc.90"]
    assert _plan("candidate", DEV, tags=tags).name == "0.3.6-rc.11"


def test_an_urgent_fix_is_tried_as_a_candidate_on_main():
    assert _plan("candidate", MAIN).name == "0.3.6-rc.1"


@pytest.mark.parametrize(
    ("kwargs", "says"),
    [
        ({"ref": "refs/heads/feature/x"}, "built on dev"),
        ({"ref": "refs/tags/app-v0.3.5"}, "built on dev"),
        # The version in the code is still the published one: nobody set the next.
        ({"ref": DEV, "pyproject": "0.3.5"}, "set the next version on dev"),
        ({"ref": DEV, "pyproject": "0.3.2"}, "not newer than"),
        ({"ref": DEV, "constant": "0.3.5"}, "must be the same"),
    ],
)
def test_a_candidate_is_refused(kwargs, says):
    ref = kwargs.pop("ref")
    with pytest.raises(release.Refused, match=says):
        _plan("candidate", ref, **kwargs)


@pytest.mark.parametrize(("ref", "brings"), [(DEV, "dev"), (MAIN, "")])
def test_the_stamp_names_the_candidate_and_the_runtime_it_brings(tmp_path, ref, brings):
    constants = tmp_path / "constants.py"
    source = (ROOT / "host" / "core" / "constants.py").read_text()
    constants.write_text(source)
    release.stamp("rc.3", ref, constants)
    stamped = constants.read_text()
    assert (stamped.replace('APP_CANDIDATE = "rc.3"', 'APP_CANDIDATE = ""')
            .replace(f'APP_RUNTIME_REF = "{brings}"', 'APP_RUNTIME_REF = ""')) == source
    scope: dict = {}
    exec(compile(stamped, str(constants), "exec"), scope)
    assert scope["APP_FULL_VERSION"] == f"{scope['APP_VERSION']}-rc.3"
    assert scope["APP_RUNTIME_REF"] == brings


def test_a_stamp_that_does_not_know_its_branch_is_refused(tmp_path):
    # Quietly bringing the public runtime would test the wrong pair.
    with pytest.raises(release.Refused, match="dev or main"):
        release.stamp("rc.3", "", tmp_path / "constants.py")


@pytest.mark.parametrize("bad", ["", "rc.0", "rc1", "3", 'rc.1"\nX = "'])
def test_the_stamp_takes_nothing_but_rc_n(tmp_path, bad):
    constants = tmp_path / "constants.py"
    constants.write_text('APP_CANDIDATE = ""\n')
    with pytest.raises(release.Refused):
        release.stamp(bad, DEV, constants)
    assert constants.read_text() == 'APP_CANDIDATE = ""\n'


def test_a_file_without_the_line_is_not_stamped(tmp_path):
    constants = tmp_path / "constants.py"
    constants.write_text('APP_VERSION = "0.3.6"\n')
    with pytest.raises(release.Refused, match="no single APP_CANDIDATE"):
        release.stamp("rc.1", DEV, constants)


# --- the workflows that use it ---------------------------------------------

def _workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


def _runs(job):
    return [step.get("run", "") for step in job["steps"]]


def test_the_plan_runs_first_and_every_build_stamps_a_candidate_before_building():
    jobs = _workflow("release-app.yml")["jobs"]
    check = _runs(jobs["check"])
    assert any("app_release.py plan" in run for run in check)
    for name, build in (("build-windows", "build.ps1"), ("build-macos", "build.sh")):
        job = jobs[name]
        assert job["needs"] == "check"
        runs = _runs(job)
        stamp = next(i for i, run in enumerate(runs) if "app_release.py stamp" in run)
        assert stamp < next(i for i, run in enumerate(runs) if build in run)
        assert job["steps"][stamp]["if"] == "needs.check.outputs.candidate != ''"


def test_a_candidate_is_published_as_a_pre_release_and_a_release_is_not():
    publish = "\n".join(_runs(_workflow("release-app.yml")["jobs"]["publish"]))
    assert 'gh release create "app-v$NAME"' in publish
    # The flag rides on the candidate alone.
    assert '[[ -z "$CANDIDATE" ]] || flags+=(--prerelease' in publish
    assert '"${flags[@]}"' in publish


def test_release_notes_count_from_the_last_public_release_not_the_last_candidate():
    # With candidates matching the tag pattern, the public release's notes
    # would hold only what changed since its last candidate.
    text = (WORKFLOWS / "release-app.yml").read_text()
    assert r"--tag-pattern '^app-v[0-9]+\.[0-9]+\.[0-9]+$'" in text
    assert "--tag-pattern '^app-v'" not in text
