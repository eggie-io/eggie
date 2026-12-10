"""Windows release signing: the one-time codes SimplySign signs in with, and
the release job's order (sign in, build signed, verify, sign out)."""
from __future__ import annotations

import base64
import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WIN = ROOT / "packaging" / "windows"
WORKFLOWS = [ROOT / ".github" / "workflows" / n for n in ("release-app.yml", "sign-test-windows.yml")]


def _load_totp():
    spec = importlib.util.spec_from_file_location("eggie_totp", WIN / "totp.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


totp = _load_totp()


def _uri(secret: bytes, **params: str) -> str:
    b32 = base64.b32encode(secret).decode().rstrip("=")
    query = "&".join([f"secret={b32}", *(f"{k}={v}" for k, v in params.items())])
    return f"otpauth://totp/Certum:someone@example.com?{query}&issuer=Certum"


# RFC 6238 appendix B.
SHA1_KEY = b"12345678901234567890"
SHA256_KEY = b"12345678901234567890123456789012"


@pytest.mark.parametrize(
    ("key", "algorithm", "t", "expected"),
    [
        (SHA1_KEY, "SHA1", 59, "94287082"),
        (SHA1_KEY, "SHA1", 1111111109, "07081804"),
        (SHA256_KEY, "SHA256", 59, "46119246"),
        (SHA256_KEY, "SHA256", 1111111109, "68084774"),
        (SHA256_KEY, "SHA256", 20000000000, "77737706"),
    ],
)
def test_codes_match_rfc_6238(key, algorithm, t, expected):
    otp = totp.parse(_uri(key, algorithm=algorithm, digits="8"))
    assert totp.code(otp, t // 30) == expected


def test_a_line_without_algorithm_uses_simplysigns_sha256():
    otp = totp.parse(_uri(SHA256_KEY))
    assert (otp.algorithm, otp.digits, otp.period) == ("SHA256", 6, 30)


def test_a_pasted_line_with_quotes_and_newline_still_parses():
    otp = totp.parse(f'"{_uri(SHA256_KEY, algorithm="SHA256")}"\r\n')
    assert otp.key == SHA256_KEY


@pytest.mark.parametrize(
    "bad",
    ["", "https://example.com/?secret=ABC", "otpauth://hotp/x?secret=GEZDGNBVGY3TQOJQ",
     "otpauth://totp/x?issuer=Certum", _uri(SHA256_KEY, algorithm="MD5"),
     _uri(SHA256_KEY, period="15")],
)
def test_bad_lines_are_refused(bad):
    with pytest.raises(ValueError):
        totp.parse(bad)


def test_a_fresh_code_waits_for_a_later_window_with_time_left():
    otp = totp.parse(_uri(SHA256_KEY))
    now = [1000 * 30 + 25.0]  # window 1000, 5 s left: too little
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    period, value = totp.fresh(otp, after=-1, clock=lambda: now[0], sleep=sleep)
    assert period == 1001 and value == totp.code(otp, 1001)
    # A window already tried is skipped even with time left.
    period, _ = totp.fresh(otp, after=1001, clock=lambda: now[0], sleep=sleep)
    assert period == 1002


def test_main_prints_period_and_code_but_never_the_secret(monkeypatch, capsys):
    uri = _uri(SHA256_KEY)
    monkeypatch.setenv("CERTUM_OTPAUTH", uri)
    monkeypatch.setattr(totp.time, "time", lambda: 1000 * 30 + 1.0)
    assert totp.main([]) == 0
    out = capsys.readouterr().out
    assert out.strip() == f"1000 {totp.code(totp.parse(uri), 1000)}"
    assert base64.b32encode(SHA256_KEY).decode().rstrip("=") not in out


def test_main_fails_without_the_secret(monkeypatch, capsys):
    monkeypatch.delenv("CERTUM_OTPAUTH", raising=False)
    assert totp.main([]) == 2
    assert "CERTUM_OTPAUTH" in capsys.readouterr().err


def _windows_job(workflow: Path) -> dict:
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    hits = [job for job in jobs.values() if job.get("runs-on", "").startswith("windows")]
    assert len(hits) == 1, f"{workflow.name}: expected one Windows job"
    return hits[0]


def _index(steps: list[dict], needle: str) -> int:
    hits = [i for i, s in enumerate(steps) if needle in s.get("run", "")]
    assert hits, f"no step runs {needle!r}"
    return hits[0]


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_the_windows_job_reads_its_secrets_from_the_release_environment(workflow):
    job = _windows_job(workflow)
    assert job.get("environment") == "release"
    connect = job["steps"][_index(job["steps"], "simplysign.ps1 connect")]
    assert set(connect["env"]) == {"CERTUM_EMAIL", "CERTUM_OTPAUTH", "WINDOWS_CERT_THUMBPRINT"}


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_sign_in_build_verify_then_always_sign_out(workflow):
    steps = _windows_job(workflow)["steps"]
    connect = _index(steps, "simplysign.ps1 connect")
    build = _index(steps, "build.ps1")
    verify = _index(steps, "verify-signatures.ps1")
    disconnect = _index(steps, "simplysign.ps1 disconnect")
    upload = next(i for i, s in enumerate(steps) if "upload-artifact" in s.get("uses", ""))
    assert connect < build < verify < disconnect < upload
    assert steps[disconnect].get("if") == "always()"
    # The installer and both executables, not just one of them.
    for name in ("EggieSetup-", "eggie.exe", "eggie-app.exe"):
        assert name in steps[verify]["run"]


def test_the_signing_test_never_publishes():
    text = WORKFLOWS[1].read_text()
    assert "gh release" not in text and "contents: write" not in text


def test_build_ps1_hands_iscc_the_sign_tool_installer_iss_names():
    build = (WIN / "build.ps1").read_text()
    iss = (WIN / "installer.iss").read_text()
    name = re.search(r"^SignTool=(\w+)$", iss, re.M)
    assert name, "installer.iss names no SignTool"
    assert f"/S{name.group(1)}=" in build
    assert "/DSIGN" in build and "#ifdef SIGN" in iss
    # ISCC substitutes $f with the file to sign; without it every sign fails.
    assert "`$f\"" in build
