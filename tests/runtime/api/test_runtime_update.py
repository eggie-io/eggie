import json
import os

import pytest

from eggie_api.errors import Conflict
from eggie_api.services.runtime_update import RuntimeUpdate
from tests.runtime.api.test_api_public import console

NOW = 1_000_000


class Dirs:
    def __init__(self, tmp_path, installed="runtime-v0.1.0\n"):
        self.dir = tmp_path / "update"
        self.dir.mkdir()
        self.marker = tmp_path / "runtime.version"
        if installed is not None:
            self.marker.write_text(installed)
            self.stamp_marker(age=10_000)
        self.service = RuntimeUpdate(self.dir, self.marker, clock=lambda: NOW)

    def stamp_marker(self, age):
        os.utime(self.marker, (NOW - age, NOW - age))

    def write(self, name, content, age=0):
        path = self.dir / name
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        os.utime(path, (NOW - age, NOW - age))

    def available(self, tag="runtime-v0.2.0"):
        self.write("available.json", {"available": tag, "checked_at": 1})

    def run_status(self, state, request=1, error=None, age=0):
        self.write("status.json", {"request": request, "state": state, "error": error}, age)


@pytest.fixture
def d(tmp_path):
    return Dirs(tmp_path)


def test_a_newer_release_is_offered_without_the_tag_prefix(d):
    d.available()

    assert d.service.status() == {"installed": "0.1.0", "available": "0.2.0",
                                  "state": "idle", "error": None}


@pytest.mark.parametrize("installed, available", [
    ("runtime-v0.1.0\n", "runtime-v0.1.0"),
    ("runtime-v0.10.0\n", "runtime-v0.9.0"),
    ("main\n", "runtime-v0.2.0"),
])
def test_a_release_that_is_not_newer_than_the_installed_one_is_not_offered(tmp_path, installed, available):
    d = Dirs(tmp_path, installed)
    d.available(available)

    assert d.service.status()["available"] is None


def test_missing_or_malformed_files_mean_nothing_to_offer(tmp_path):
    d = Dirs(tmp_path, installed=None)
    assert d.service.status() == {"installed": None, "available": None,
                                  "state": "idle", "error": None}
    d.write("available.json", "{not json")
    d.write("status.json", "[]")
    d.write("request", "x")
    assert d.service.status()["state"] == "idle"


def test_a_request_not_yet_picked_up_is_running(d):
    d.run_status("done", request=4)
    d.write("request", "5", age=30)

    assert d.service.status()["state"] == "running"


def test_a_request_not_picked_up_for_two_minutes_has_failed(d):
    d.run_status("done", request=4)
    d.write("request", "5", age=121)

    assert d.service.status() == {"installed": "0.1.0", "available": None, "state": "failed",
                                  "error": "The updater inside Eggie did not start."}


def test_an_update_running_for_half_an_hour_has_failed(d):
    d.write("request", "1")
    d.run_status("running", age=1801)

    assert d.service.status()["error"] == "The update did not finish."


def test_an_update_running_for_a_while_is_still_running(d):
    d.write("request", "1")
    d.run_status("running", age=1700)

    assert d.service.status()["state"] == "running"


def test_a_failed_update_carries_its_error(d):
    d.write("request", "1")
    d.run_status("failed", error="docker pull failed")

    assert (d.service.status()["state"], d.service.status()["error"]) == ("failed", "docker pull failed")


def test_a_failure_an_install_has_since_overtaken_is_not_shown(d):
    d.write("request", "1")
    d.run_status("failed", error="docker pull failed", age=500)
    d.stamp_marker(age=100)

    status = d.service.status()
    assert (status["state"], status["error"]) == ("idle", None)


def test_an_update_interrupted_by_a_restart_is_not_still_running_once_an_install_finished(d):
    d.write("request", "1", age=600)
    d.run_status("running", age=500)
    d.stamp_marker(age=100)

    assert d.service.status()["state"] == "idle"


def test_an_unstarted_request_is_overtaken_by_a_later_install(d):
    d.run_status("done", request=4, age=900)
    d.write("request", "5", age=500)
    d.stamp_marker(age=100)

    assert d.service.status()["state"] == "idle"


def test_a_running_update_with_no_marker_stays_running(d):
    d.write("request", "1")
    d.run_status("running", age=100)
    d.marker.unlink()

    assert d.service.status()["state"] == "running"


def test_a_failure_after_a_rollback_install_is_still_shown(d):
    d.write("request", "1")
    d.stamp_marker(age=500)
    d.run_status("failed", error="update failed, rolled back", age=100)

    status = d.service.status()
    assert (status["state"], status["error"]) == ("failed", "update failed, rolled back")


def test_requesting_bumps_the_counter_once_and_reports_running(d):
    d.available()
    d.write("request", "4")
    d.run_status("done", request=4)

    out = d.service.request()

    assert (d.dir / "request").read_text() == "5"
    assert out["state"] == "running"


def test_requesting_while_running_is_refused(d):
    d.available()
    d.write("request", "1")
    d.run_status("running")

    with pytest.raises(Conflict) as e:
        d.service.request()

    assert e.value.code == "update_running"
    assert (d.dir / "request").read_text() == "1"


def test_requesting_with_nothing_newer_is_refused(d):
    with pytest.raises(Conflict) as e:
        d.service.request()

    assert e.value.code == "update_not_available"
    assert not (d.dir / "request").exists()


def test_the_routes_are_console_only(env):
    assert console(env.app, env.client).get("/api/runtime/update").status_code == 200
    assert env.client.get("/runtime/update").status_code == 404


# --- a VM installed from a branch: the dev channel --------------------------

COMMIT = "0e1f2a3" + "b" * 33


def on_dev(tmp_path, commit=COMMIT, digest="d", age=1_000):
    d = Dirs(tmp_path, "dev\n")
    d.install = lambda commit, digest="d", age=0: (
        d.marker.with_name("runtime.build").write_text(f"dev {commit} sha256:{digest} sha256:{digest}\n"),
        os.utime(d.marker.with_name("runtime.build"), (NOW - age, NOW - age)))
    d.install(commit, digest, age)
    return d


def test_a_branch_is_shown_with_the_commit_it_was_built_from(tmp_path):
    status = on_dev(tmp_path).service.status()
    assert status["installed"].startswith("dev (0e1f2a3-")
    assert status["available"] is None


def test_a_branch_with_no_images_of_its_own_is_shown_by_name(tmp_path):
    assert Dirs(tmp_path, "feature/x\n").service.status()["installed"] == "feature/x"


def test_a_build_recorded_for_another_branch_is_not_shown(tmp_path):
    d = on_dev(tmp_path)
    d.marker.write_text("local\n")
    assert d.service.status()["installed"] == "local"


def test_a_branch_offered_its_own_name_has_a_newer_build_waiting(tmp_path):
    d = on_dev(tmp_path)
    d.available("dev")

    assert d.service.status()["available"] == "dev (newer build)"
    d.service.request()
    assert (d.dir / "request").read_text() == "1"


def test_a_build_installed_since_the_last_check_is_no_longer_offered(tmp_path):
    # The boot update installs it without running the check again.
    d = on_dev(tmp_path)
    d.write("available.json", {"available": "dev", "checked_at": 1}, age=500)
    d.install("c" * 40, age=100)

    assert d.service.status()["available"] is None


def test_a_branch_is_not_offered_another_branch_or_a_release(tmp_path):
    d = on_dev(tmp_path)
    for other in ("main", "runtime-v9.0.0"):
        d.available(other)
        assert d.service.status()["available"] is None
    with pytest.raises(Conflict):
        d.service.request()


@pytest.mark.parametrize("before, after", [
    ((COMMIT, "d"), ("c" * 40, "d")),
    ((COMMIT, "d"), (COMMIT, "e")),  # the same commit built again
    (("-", "d"), ("-", "e")),  # pushed by hand: only the digests move
])
def test_another_build_of_a_branch_reads_as_a_different_install(tmp_path, before, after):
    # The name stays "dev"; the console compares `installed` to know it must reload.
    d = on_dev(tmp_path, *before)
    was = d.service.status()["installed"]
    d.install(*after)

    assert d.service.status()["installed"] != was


def test_a_rolled_back_branch_update_reads_as_the_same_install_with_an_error(tmp_path):
    # The rollback writes the marker again; the console must not take it for success.
    d = on_dev(tmp_path)
    was = d.service.status()["installed"]
    d.write("request", "1", age=300)
    d.stamp_marker(age=50)
    d.run_status("failed", error="did not install", age=10)

    status = d.service.status()
    assert (status["installed"], status["state"], status["error"]) == (was, "failed", "did not install")
