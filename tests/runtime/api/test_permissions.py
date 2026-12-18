from __future__ import annotations

import os
from pathlib import Path

from eggie_api.infra import permissions

GID = os.getgid()


def _mode(path: Path) -> int:
    return path.lstat().st_mode & 0o7777


def _copied_in(tmp_path: Path) -> Path:
    """What `cp -r` leaves: the source's 755/644, whatever the umask or ACL."""
    project = tmp_path / "projects" / "blog"
    (project / ".eggie" / "sub").mkdir(parents=True)
    (project / ".eggie" / "overlay.yml").write_text("services: {}\n")
    (project / ".eggie" / "run.sh").write_text("#!/bin/sh\n")
    for folder in (project, project / ".eggie", project / ".eggie" / "sub"):
        folder.chmod(0o755)
    (project / ".eggie" / "overlay.yml").chmod(0o644)
    (project / ".eggie" / "run.sh").chmod(0o755)
    return project


def _writable(tmp_path: Path) -> Path:
    project = tmp_path / "projects" / "blog"
    (project / ".eggie").mkdir(parents=True)
    (project / ".eggie" / "overlay.yml").write_text("services: {}\n")
    project.chmod(0o2775)
    (project / ".eggie").chmod(0o2775)
    (project / ".eggie" / "overlay.yml").chmod(0o664)
    return project


def test_writable_project_needs_nothing(tmp_path):
    project = _writable(tmp_path)
    assert permissions.needs_repair(project, [".", ".eggie"], GID) == []


def test_copied_in_files_are_reported(tmp_path):
    project = _copied_in(tmp_path)
    assert permissions.needs_repair(project, [".", ".eggie"], GID) == [".", ".eggie"]


def test_folder_check_ignores_its_contents(tmp_path):
    project = _writable(tmp_path)
    (project / "data").mkdir(mode=0o700)
    assert permissions.needs_repair(project, ["."], GID) == []


def test_missing_and_symlinked_paths_are_skipped(tmp_path):
    project = _writable(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("x")
    outside.chmod(0o600)
    (project / ".gitignore").symlink_to(outside)
    assert permissions.needs_repair(project, [".gitignore", ".git"], GID) == []


def test_repair_fixes_named_paths_only(tmp_path):
    project = _copied_in(tmp_path)
    data = project / "data"
    data.mkdir()
    (data / "pg").write_text("x")
    (data / "pg").chmod(0o600)
    data.chmod(0o700)

    permissions.repair(project, [".", ".eggie"], GID)

    assert _mode(project) & 0o2070 == 0o2070
    assert _mode(project / ".eggie" / "sub") & 0o2070 == 0o2070
    assert _mode(project / ".eggie" / "run.sh") & 0o070 == 0o070
    assert _mode(project / ".eggie" / "overlay.yml") == 0o664
    # A database's data folder must stay closed, or the database refuses to start.
    assert _mode(data) == 0o700
    assert _mode(data / "pg") == 0o600
    assert permissions.needs_repair(project, [".", ".eggie"], GID) == []


def test_repair_leaves_symlink_targets_alone(tmp_path):
    project = _writable(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("x")
    outside.chmod(0o600)
    (project / ".gitignore").symlink_to(outside)
    (project / ".eggie" / "link").symlink_to(outside)

    permissions.repair(project, [".gitignore", ".eggie"], GID)

    assert _mode(outside) == 0o600


def test_main_repairs_from_argv(tmp_path):
    project = _copied_in(tmp_path)
    assert permissions.main(["--gid", str(GID), "--project", str(project), ".eggie"]) == 0
    assert _mode(project / ".eggie" / "overlay.yml") == 0o664


# --- ensure_writable: the API side, which runs the repair as root only when needed

from eggie_api.infra import docker
from eggie_api.infra.runner import Completed
from tests.runtime.api.conftest import FakeRunner


def test_ensure_writable_runs_nothing_when_writable(tmp_path):
    project = _writable(tmp_path)
    runner = FakeRunner()
    assert docker.ensure_writable(runner, project, (".", ".eggie")) is None
    assert not [a for a in runner.calls if "run" in a]


def test_ensure_writable_repairs_only_what_needs_it(tmp_path):
    project = _writable(tmp_path)
    project.chmod(0o755)
    runner = FakeRunner()
    runs = []
    runner.on_docker_run = lambda argv: runs.append(argv) or Completed(0, "", "")

    assert docker.ensure_writable(runner, project, (".", ".eggie")) is None

    [argv] = runs
    assert ["--user", "0"] == argv[argv.index("--user"):argv.index("--user") + 2]
    assert f"{project}:{project}" in argv
    assert argv.count("-v") == 1
    assert argv[argv.index("-m") + 1] == "eggie_api.infra.permissions"
    assert argv[argv.index("--gid") + 1] == str(project.parent.stat().st_gid)
    assert argv[-3:] == ["--project", str(project), "."]


def test_ensure_writable_failure_names_the_fix(tmp_path):
    project = _copied_in(tmp_path)
    runner = FakeRunner()
    runner.on_docker_run = lambda argv: Completed(1, "", "chmod: denied")

    message = docker.ensure_writable(runner, project, (".", ".eggie"))

    assert str(project) in message
    assert "chmod: denied" in message


def test_a_shared_repo_with_history_needs_nothing(tmp_path):
    # git writes objects 0444 even under --shared=group, and never rewrites them.
    import subprocess
    project = _writable(tmp_path)
    # The umask Eggie's own git runs under (infra/github.py).
    git = ["sh", "-c", 'umask 002 && exec "$@"', "sh",
           "git", "-C", str(project), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q", "--shared=group"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    assert permissions.needs_repair(project, [".git"], GID) == []


def test_read_only_files_become_group_readable_not_writable(tmp_path):
    project = _copied_in(tmp_path)
    (project / ".eggie" / "overlay.yml").chmod(0o400)
    permissions.repair(project, [".eggie"], GID)
    assert _mode(project / ".eggie" / "overlay.yml") == 0o440


def test_a_folder_the_api_cannot_enter_is_reported_not_raised(tmp_path):
    project = _copied_in(tmp_path)
    project.chmod(0o600)
    try:
        assert permissions.needs_repair(project, [".", ".eggie"], GID) == [".", ".eggie"]
    finally:
        project.chmod(0o755)


def test_the_fix_command_names_only_the_paths_that_need_it(tmp_path):
    # A whole-tree chmod would open a database's data folder.
    project = _copied_in(tmp_path)
    runner = FakeRunner()
    runner.on_docker_run = lambda argv: Completed(1, "", "chmod: denied")

    message = docker.ensure_writable(runner, project, (".", ".eggie"))

    assert f"sudo chgrp docker {project} && sudo chmod g+rwxs {project}" in message
    assert (f"sudo chgrp -R docker {project}/.eggie && "
            f"sudo chmod -R g+rwX {project}/.eggie") in message
    assert f"chmod -R g+rwX {project} " not in message


def test_a_missing_own_image_is_named(tmp_path):
    project = _copied_in(tmp_path)
    runner = FakeRunner()
    runner.own_image = Completed(1, "", "no such container")
    assert "its own image was not found" in docker.ensure_writable(runner, project, ["."])
