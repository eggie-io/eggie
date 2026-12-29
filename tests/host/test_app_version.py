"""The app's own version: one number in two files, and never a candidate here."""
from pathlib import Path

from host.core import app_update, constants

REPO = Path(__file__).resolve().parents[2]


def test_pyproject_and_the_app_carry_the_same_number():
    lines = (REPO / "pyproject.toml").read_text(encoding="utf-8").splitlines()
    versions = [l.split('"')[1] for l in lines if l.startswith('version = "')]
    assert versions and versions[0] == constants.APP_VERSION


def test_the_repository_is_never_a_candidate():
    # Only the release workflow's checkout carries "rc.N"; committed, every
    # build from here on would call itself that candidate.
    assert constants.APP_CANDIDATE == ""
    assert constants.APP_FULL_VERSION == constants.APP_VERSION
    assert app_update.parse_version(constants.APP_VERSION) is not None
    assert not app_update.is_candidate(constants.APP_VERSION)
