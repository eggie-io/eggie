"""The API's own umask. A login account is never the API's uid, so it reaches a
project the API made through the docker group -- and must, even on a machine
whose projects folder has no default ACL to open new entries for it."""
import os
import stat

import pytest

from eggie_api import __main__ as entry
from eggie_api.infra.migrate import SchemaTooNew
from tests.runtime.api.conftest import _create


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture
def api_umask():
    previous = os.umask(entry.UMASK)
    yield
    os.umask(previous)


def test_main_sets_the_umask_before_it_creates_anything(monkeypatch):
    seen = []

    def build(config):
        current = os.umask(0)
        os.umask(current)
        seen.append(current)
        raise SchemaTooNew("stop before the server starts")

    monkeypatch.setattr(entry, "build", build)
    previous = os.umask(0o022)
    try:
        with pytest.raises(SystemExit):
            entry.main()
    finally:
        os.umask(previous)
    assert seen == [0o002]


def test_a_project_made_in_the_console_is_group_writable_without_a_default_acl(
        env, api_umask):
    # tmp_path carries no default ACL: the modes below are the umask's alone.
    assert _create(env, "shop", web=[{"service": "web", "port": 80}]).status_code == 201
    folder = env.config.projects_root / "shop"
    for made in (folder, folder / ".eggie"):
        assert _mode(made) & 0o070 == 0o070, f"{made} is closed to the docker group"
    assert _mode(folder / ".eggie" / "project.yml") & 0o060 == 0o060
