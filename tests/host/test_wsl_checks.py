from host.providers.wsl_checks import diagnose_wsl2


class R:
    def __init__(self, out=b"", rc=0):
        self.returncode, self.stdout, self.stderr = rc, out, b""


def test_reports_wsl_version_present():
    def runner(argv):
        if argv[0] != "wsl.exe":
            return R(out=b"1\r\n1\r\n")
        return R(out="WSL-Version: 2.6.1.0\r\n".encode("utf-16-le"))
    diag = diagnose_wsl2(runner)
    labels = {c.label: c.ok for c in diag.checks}
    assert labels["wsl --version available"] is True
    assert diag.ok is True


def test_doctor_names_a_virtual_machine_platform_that_is_off():
    def runner(argv):
        if argv[0] != "wsl.exe":
            return R(out=b"0\r\n2\r\n")
        return R(out="WSL version: 2.6.1.0\r\n".encode("utf-16-le"))
    failed = [c for c in diagnose_wsl2(runner).checks if not c.ok]
    assert ["Virtual Machine Platform" in c.label for c in failed] == [True]


def test_reports_wsl_version_missing_with_fix():
    def runner(argv):
        return R(out=b"", rc=1)
    diag = diagnose_wsl2(runner)
    missing = [c for c in diag.checks if c.label == "wsl --version available"][0]
    assert missing.ok is False
    assert "wsl --update" in (missing.fix or "")
    assert diag.ok is False
