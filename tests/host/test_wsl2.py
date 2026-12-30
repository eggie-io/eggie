import pytest

from pathlib import Path
from host.core.events import error_code, failure_reason
from host.core.provider import ProviderError
from host.providers.wsl2 import Wsl2Provider


class FakeRunner:
    """Records argv, returns a scripted (returncode, stdout, stderr)."""
    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.calls = []
        self._out, self._err, self._rc = stdout, stderr, returncode

    def __call__(self, argv):
        self.calls.append(argv)
        class R:
            returncode = self._rc
            stdout = self._out
            stderr = self._err
        return R()


# A CODEX_HOME nothing can be written under, so no test reaches the real ~/.codex.
_NO_CODEX = {"CODEX_HOME": "/dev/null/codex"}


def make(runner, install_dir=Path("/tmp/inst"), rootfs=Path("/tmp/ubuntu.tar.gz"),
         spawner=None, env=None):
    return Wsl2Provider(
        distro="eggie-vm",
        install_dir=install_dir,
        rootfs=rootfs,
        wsl="wsl.exe",
        runner=runner,
        spawner=spawner if spawner is not None else [].append,
        env=_NO_CODEX if env is None else env,
    )


def test_exec_builds_passthrough_argv_and_decodes_utf8():
    r = FakeRunner(stdout=b"Linux 6.6\n")
    result = make(r).exec(["uname", "-sr"])
    assert r.calls[-1] == ["wsl.exe", "-d", "eggie-vm", "--cd", "~", "--", "uname", "-sr"]
    assert result.stdout == "Linux 6.6"
    assert result.ok is True


def test_exec_root_inserts_user_root():
    r = FakeRunner()
    make(r).exec(["id", "-un"], root=True)
    assert r.calls[-1] == ["wsl.exe", "-d", "eggie-vm", "-u", "root", "--cd", "~", "--", "id", "-un"]


def test_exists_true_when_distro_in_list():
    listing = "eggie-vm\r\nUbuntu\r\n".encode("utf-16-le")
    r = FakeRunner(stdout=listing)
    assert make(r).exists() is True
    assert r.calls[-1] == ["wsl.exe", "-l", "-q"]


def test_exists_false_when_absent():
    r = FakeRunner(stdout="Ubuntu\r\n".encode("utf-16-le"))
    assert make(r).exists() is False


def test_create_imports_then_enables_systemd_then_reboots(tmp_path):
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    install = tmp_path / "inst"
    r = FakeRunner()
    make(r, install_dir=install, rootfs=rootfs).create()
    argvs = r.calls
    assert argvs[0][:2] == ["wsl.exe", "--import"]
    assert argvs[0][2] == "eggie-vm"
    assert str(install) in argvs[0][3]
    assert str(rootfs) in argvs[0][4]
    assert argvs[0][-2:] == ["--version", "2"]
    # systemd fixup runs as root, writes wsl.conf
    assert any("-u" in a and "root" in a and "wsl.conf" in " ".join(a) for a in argvs)
    # terminates so systemd takes effect, then boots again
    terminate = argvs.index(["wsl.exe", "--terminate", "eggie-vm"])
    assert ["wsl.exe", "-d", "eggie-vm", "--cd", "~", "--", "true"] in argvs[terminate:]


def test_create_terminates_without_a_poweroff_wait(tmp_path):
    # systemd is not running yet after the import, so there is nothing to
    # power off; the graceful path would only wait out its 30 s poll.
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    r = FakeRunner()
    make(r, install_dir=tmp_path / "inst", rootfs=rootfs).create()
    assert not any("poweroff" in a for a in r.calls)
    assert ["wsl.exe", "--terminate", "eggie-vm"] in r.calls


def test_create_rejects_a_rootfs_path_that_does_not_exist():
    r = FakeRunner()
    try:
        make(r, rootfs=Path("/tmp/definitely-not-here.wsl")).create()
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as e:
        assert "definitely-not-here" in str(e)
    assert r.calls == [], "must not shell out to wsl.exe with a bad rootfs"


def test_create_raises_when_import_fails(tmp_path):
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    r = FakeRunner(stderr="Invalid distro name".encode("utf-16-le"), returncode=1)
    try:
        make(r, install_dir=tmp_path / "inst", rootfs=rootfs).create()
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "Invalid distro name" in str(e)


def test_stop_terminates_and_destroy_unregisters():
    r = FakeRunner()
    p = make(r)
    p.stop()
    assert r.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]
    p.destroy()
    assert r.calls[-1] == ["wsl.exe", "--unregister", "eggie-vm"]


def test_start_holds_the_vm_open_so_wsl_does_not_idle_it_out():
    spawned = []
    make(ScriptedRunner("pgrep"), spawner=spawned.append).start()
    assert len(spawned) == 1
    assert spawned[0][:5] == ["wsl.exe", "-d", "eggie-vm", "-u", "root"]
    assert "exec -a eggie-hold sleep infinity" in spawned[0]


def test_start_does_not_stack_a_second_hold_on_a_held_vm():
    spawned = []
    make(FakeRunner(), spawner=spawned.append).start()
    assert spawned == []


class ScriptedRunner(FakeRunner):
    """Fails only the calls whose argv contains `fail_on`; everything else
    succeeds. Enough to fail one step of a multi-command operation."""

    def __init__(self, fail_on, stderr=b"", **kwargs):
        super().__init__(**kwargs)
        self._fail_on = fail_on
        self._fail_err = stderr

    def __call__(self, argv):
        self.calls.append(argv)
        failed = self._fail_on in " ".join(argv)
        err, out = self._fail_err, self._out

        class R:
            returncode = 1 if failed else 0
            stdout = b"" if failed else out
            stderr = err if failed else b""
        return R()


def _raises(call, needle):
    try:
        call()
    except RuntimeError as e:
        assert needle in str(e), str(e)
        return str(e)
    raise AssertionError(f"expected a RuntimeError mentioning {needle!r}")


def test_create_stops_when_the_systemd_write_fails(tmp_path):
    # Unchecked, systemd stays off and the only symptom is bootstrap dying
    # minutes later at `systemctl enable --now docker`.
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    r = ScriptedRunner("wsl.conf", stderr=b"bash: /etc/wsl.conf: Read-only file system")
    provider = make(r, install_dir=tmp_path / "inst", rootfs=rootfs)

    message = _raises(provider.create, "systemd")
    assert "Read-only file system" in message, "the guest's own words must survive"
    assert not any("--terminate" in " ".join(a) for a in r.calls), \
        "a broken VM must not be reported as created"


def test_create_never_rewrites_wsl_conf_on_a_distro_that_already_exists(tmp_path):
    # create() truncates wsl.conf. That is safe only because --import refuses
    # an existing distro, whose file holds the runtime's [user], [automount]
    # and [interop]: losing them would put C: back at /mnt/c.
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    r = ScriptedRunner("--import", stderr="A distribution with the supplied "
                                          "name already exists.".encode("utf-16-le"))
    provider = make(r, install_dir=tmp_path / "inst", rootfs=rootfs)

    _raises(provider.create, "could not be created")
    assert not any("wsl.conf" in " ".join(a) for a in r.calls)


def test_start_reports_a_distro_that_does_not_exist(tmp_path):
    r = ScriptedRunner("true", stderr="There is no distribution with the "
                                      "supplied name.".encode("utf-16-le"))
    _raises(make(r).start, "could not be started")


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_windows_error_on_start_reads_normally_and_keeps_its_code(stream):
    from host.core.events import error_code
    from host.core.provider import ProviderError

    said = ("This operation returned because the timeout period expired.\r\n"
            "Error code: Wsl/Service/CreateInstance/CreateVm/HCS/0x800705b4\r\n")
    r = FakeRunner(**{stream: said.encode("utf-16-le")}, returncode=4294967295)
    with pytest.raises(ProviderError) as e:
        make(r).start()
    assert said.replace("\r\n", "\n").strip() in str(e.value)
    assert error_code(e.value) == "vm_start_failed:0x800705b4"


def test_stop_and_destroy_report_failures_instead_of_claiming_success():
    stop = ScriptedRunner("--terminate",
                          stderr="no distribution".encode("utf-16-le"))
    _raises(make(stop).stop, "could not be stopped")

    destroy = ScriptedRunner("--unregister",
                             stderr="no distribution".encode("utf-16-le"))
    _raises(make(destroy).destroy, "could not be removed")


def test_running_reads_the_running_list_without_booting_the_distro():
    # Any `wsl -d` boots the distro, so a probe using exec() restarts a VM
    # the user just stopped.
    r = FakeRunner(stdout="Ubuntu\r\neggie-vm\r\n".encode("utf-16-le"))
    assert make(r).running() is True
    assert r.calls == [["wsl.exe", "-l", "--running", "-q"]]


def test_running_false_when_the_distro_is_stopped():
    # With nothing running, wsl.exe prints a sentence and exits non-zero.
    r = FakeRunner(stdout="There are no running distributions.\r\n".encode("utf-16-le"),
                   returncode=1)
    assert make(r).running() is False


# What wsl.exe prints when its service gives up on the utility VM. It comes
# back through exec()'s passthrough as well as from wsl.exe's own commands.
_HUNG = ("A connection attempt failed because the connected party did not "
         "properly respond after a period of time.\r\n"
         "Error code: Wsl/Service/CreateInstance/0x8007274c\r\n")


def test_a_hung_wsl_is_reported_as_unresponsive_not_as_a_failed_command():
    from host.core.provider import VmUnresponsive

    for stderr in (_HUNG.encode(), _HUNG.encode("utf-16-le")):
        r = FakeRunner(stderr=stderr, returncode=4294967295)
        try:
            make(r).exec(["cat", "/opt/eggie/api.token"], root=True)
        except VmUnresponsive as e:
            assert "0x8007274c" in str(e)
        else:
            raise AssertionError("a hung WSL must not look like a missing file")


def test_a_command_failing_inside_the_vm_still_returns_its_result():
    r = FakeRunner(stderr=b"cat: /opt/eggie/api.token: No such file or directory",
                   returncode=1)
    result = make(r).exec(["cat", "/opt/eggie/api.token"], root=True)
    assert result.returncode == 1


def test_recover_restarts_only_this_vm():
    r = FakeRunner()
    make(r).recover()
    assert ["wsl.exe", "--terminate", "eggie-vm"] in r.calls
    assert ["wsl.exe", "--shutdown"] not in r.calls
    assert ["wsl.exe", "-d", "eggie-vm", "--cd", "~", "--", "true"] in r.calls


def test_recover_everything_shuts_all_of_wsl_down_first():
    r = FakeRunner()
    make(r).recover(everything=True)
    assert r.calls[0] == ["wsl.exe", "--shutdown"]
    assert ["wsl.exe", "-d", "eggie-vm", "--cd", "~", "--", "true"] in r.calls


def test_recover_reports_a_vm_still_not_answering():
    from host.core.provider import VmUnresponsive

    r = ScriptedRunner("-- true", stderr=_HUNG.encode())
    try:
        make(r).recover()
    except VmUnresponsive:
        return
    raise AssertionError("a restart that did not help must say so")


def test_the_windows_installer_updates_silently_and_closes_the_running_app(tmp_path):
    spawned = []
    provider = Wsl2Provider(distro="eggie-vm", install_dir=Path("/tmp/inst"),
                           rootfs=Path("/tmp/ubuntu.tar.gz"), wsl="wsl.exe",
                           runner=FakeRunner(), spawner=spawned.append, arch="amd64")
    assert provider.installer_asset("0.2.0") == "EggieSetup-0.2.0.exe"
    provider.launch_installer(Path("C:/cache/EggieSetup-0.2.0.exe"))
    (argv,) = spawned
    assert argv[0].endswith("EggieSetup-0.2.0.exe")
    assert {"/SILENT", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/NORESTART"} <= set(argv[1:])




class PrefixRunner:
    """Answers by argv prefix; records every call."""
    def __init__(self, answers):
        self.calls, self._answers = [], answers

    def __call__(self, argv):
        self.calls.append(argv)
        for prefix, (rc, out) in self._answers.items():
            if tuple(argv[:len(prefix)]) == prefix:
                break
        else:
            rc, out = 0, b""

        class R:
            returncode = rc
            stdout = out
            stderr = b""
        return R()


def _stopper(runner, clock_values):
    ticks = iter(clock_values)
    return Wsl2Provider(distro="eggie-vm", wsl="wsl.exe", runner=runner,
                        spawner=[].append, sleep=lambda s: None,
                        clock=lambda: next(ticks))


RUNNING = ("eggie-vm\r\n").encode("utf-16-le")


class PoweroffEnds(PrefixRunner):
    """The distro reports running until poweroff has been issued."""
    def __call__(self, argv):
        result = super().__call__(argv)
        if argv[:3] == ["wsl.exe", "-l", "--running"]:
            ended = any("poweroff" in c for c in self.calls)

            class R:
                returncode = 1 if ended else 0
                stdout = b"" if ended else RUNNING
                stderr = b""
            return R()
        return result


def test_stop_powers_off_through_systemd_before_terminating():
    runner = PoweroffEnds({})
    _stopper(runner, [0, 1]).stop()
    assert ["wsl.exe", "-d", "eggie-vm", "-u", "root", "--cd", "~", "--",
            "systemctl", "poweroff"] in runner.calls
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


def test_stop_on_a_stopped_distro_does_not_boot_it():
    runner = PrefixRunner({("wsl.exe", "-l", "--running", "-q"): (1, b"")})
    _stopper(runner, [0, 1]).stop()
    assert not any(c[:2] == ["wsl.exe", "-d"] for c in runner.calls)
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


def test_stop_terminates_even_when_poweroff_fails():
    runner = PoweroffEnds({
        ("wsl.exe", "-d", "eggie-vm", "-u", "root", "--cd", "~", "--", "systemctl"): (1, b"boom"),
    })
    _stopper(runner, [0, 1]).stop()
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


def test_stop_gives_up_waiting_after_thirty_seconds_and_terminates():
    runner = PrefixRunner({("wsl.exe", "-l", "--running", "-q"): (0, RUNNING)})
    _stopper(runner, [0, 10, 20, 31]).stop()
    polls = [c for c in runner.calls if c[:3] == ["wsl.exe", "-l", "--running"]]
    assert len(polls) == 4  # one to see it up, three while waiting
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


def test_stop_terminates_when_the_hung_wsl_rejects_poweroff():
    hung = _HUNG.encode()

    class Hung(PrefixRunner):
        def __call__(self, argv):
            result = super().__call__(argv)
            if "poweroff" in argv:
                class R:
                    returncode = 4294967295
                    stdout = b""
                    stderr = hung
                return R()
            return result

    runner = Hung({("wsl.exe", "-l", "--running", "-q"): (0, RUNNING)})
    _stopper(runner, [0, 1]).stop()
    polls = [c for c in runner.calls if c[:3] == ["wsl.exe", "-l", "--running"]]
    assert len(polls) == 1, "a hung poweroff must not be waited out"
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


def test_stop_terminates_when_the_hung_wsl_rejects_the_running_poll():
    hung = _HUNG.encode()

    class HungPoll(PrefixRunner):
        def __call__(self, argv):
            result = super().__call__(argv)
            if argv[:3] == ["wsl.exe", "-l", "--running"]:
                class R:
                    returncode = 4294967295
                    stdout = b""
                    stderr = hung
                return R()
            return result

    runner = HungPoll({})
    _stopper(runner, [0, 1]).stop()
    assert runner.calls[-1] == ["wsl.exe", "--terminate", "eggie-vm"]


# --- Connecting Codex: Eggie marks the projects folder trusted --------------

UNC_KEY = r"\\?\unc\wsl.localhost\eggie-vm\opt\eggie\projects"


def test_connecting_codex_trusts_the_projects_folder_and_runs_no_wsl(tmp_path):
    import tomllib
    r = FakeRunner()
    provider = make(r, env={"CODEX_HOME": str(tmp_path)})

    assert provider.agent_connected("codex") is False
    provider.connect_agent("codex")

    assert r.calls == []
    projects = tomllib.loads((tmp_path / "config.toml").read_text())["projects"]
    assert projects == {UNC_KEY: {"trust_level": "trusted"},
                        "/opt/eggie/projects": {"trust_level": "trusted"}}


LIST_RUNNING = ("wsl.exe", "-l", "--running")
IN_VM = ("wsl.exe", "-d", "eggie-vm")


@pytest.mark.parametrize("signed_in", [True, False])
def test_codex_counts_as_connected_only_while_signed_in_inside_the_vm(tmp_path, signed_in):
    r = PrefixRunner({LIST_RUNNING: (0, RUNNING),
                      IN_VM: (0 if signed_in else 1, b"")})
    provider = make(r, env={"CODEX_HOME": str(tmp_path)})
    provider.connect_agent("codex")

    assert provider.agent_connected("codex") is signed_in
    assert r.calls[-1][-3:] == ["test", "-s", ".codex/auth.json"]


def test_a_stopped_vm_is_never_booted_to_check_codex_sign_in(tmp_path):
    r = PrefixRunner({LIST_RUNNING: (1, b"")})
    provider = make(r, env={"CODEX_HOME": str(tmp_path)})
    provider.connect_agent("codex")

    assert provider.agent_connected("codex") is True
    assert not any(tuple(call[:3]) == IN_VM for call in r.calls)


def test_a_codex_config_eggie_cannot_read_does_not_fail_the_connection(tmp_path):
    (tmp_path / "config.toml").write_text("model = \n")
    provider = make(FakeRunner(), env={"CODEX_HOME": str(tmp_path)})

    assert "ask" in provider.connect_agent("codex")
    assert (tmp_path / "config.toml").read_text() == "model = \n"
    assert provider.agent_connected("codex") is False


def test_connecting_any_other_agent_runs_nothing():
    r = FakeRunner()
    with pytest.raises(ValueError):
        make(r).connect_agent("claude-code")
    assert r.calls == []


def test_failures_carry_their_catalogued_code(tmp_path):
    from host.core.provider import ProviderError
    rootfs = tmp_path / "ubuntu.tar.gz"
    rootfs.write_bytes(b"")
    failing = make(FakeRunner(returncode=1), install_dir=tmp_path / "i", rootfs=rootfs)
    for call, code in ((failing.create, "vm_import_failed"),
                       (failing.stop, "vm_stop_failed"),
                       (failing.destroy, "vm_remove_failed"),
                       (failing.start, "vm_start_failed")):
        with pytest.raises(ProviderError) as e:
            call()
        assert e.value.code == code

    with pytest.raises(FileNotFoundError) as e:
        make(FakeRunner(), rootfs=tmp_path / "missing").create()
    assert e.value.code == "rootfs_missing"


def test_a_warning_from_wsl_does_not_hide_why_the_import_failed(tmp_path):
    # WSL prints warnings on stderr and the error itself on stdout.
    rootfs = tmp_path / "u.wsl"
    rootfs.write_bytes(b"x")
    r = FakeRunner(
        stdout="WSL2 is unable to start.\r\nError code: Wsl/Service/RegisterDistro/"
               "CreateVm/HCS/HCS_E_HYPERV_NOT_INSTALLED\r\n".encode("utf-16-le"),
        stderr="wsl: Failed to detect nested virtualization support, error: "
               "HCS_E_SERVICE_NOT_AVAILABLE\r\n".encode("utf-16-le"),
        returncode=4294967295)
    provider = Wsl2Provider(install_dir=tmp_path / "vm", rootfs=rootfs, runner=r)
    with pytest.raises(ProviderError) as e:
        provider.create()
    assert "nested virtualization" in str(e.value)
    # The event keeps 200 characters; WSL's code is the last line of a long text.
    assert "CreateVm/HCS/HCS_E_HYPERV_NOT_INSTALLED" in failure_reason(e.value, home="", user="")


def test_the_error_code_is_the_errors_own_not_a_warnings(tmp_path):
    r = FakeRunner(stdout="Nope.\r\nError code: Wsl/Service/0x80070005\r\n".encode("utf-16-le"),
                   stderr="wsl: a warning, error: 0x80041002\r\n".encode("utf-16-le"),
                   returncode=1)
    with pytest.raises(ProviderError) as e:
        make(r).destroy()
    assert error_code(e.value) == "vm_remove_failed:0x80070005"
