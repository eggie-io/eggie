"""One-time codes for SimplySign Desktop's sign-in on the Windows release runner.

The code-signing key lives in Certum's cloud; SimplySign Desktop opens a session
to it with the account e-mail and a TOTP code (RFC 6238). The secret is the
otpauth://totp/... line of the QR code shown when the SimplySign app is linked.

    python totp.py [--after PERIOD]

reads that line from CERTUM_OTPAUTH and prints "<period> <code>". It waits for a
code with at least MIN_LEFT seconds of its window left, and, with --after, for a
window later than PERIOD: SimplySign refuses a second try within a window whose
code it already rejected. The secret is never printed.

Standard library only: it runs from the build venv before anything else is
imported, and is tested on Linux (tests/test_windows_signing.py).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import os
import struct
import sys
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

MIN_LEFT = 20
_ALGORITHMS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


@dataclass(frozen=True)
class Otp:
    key: bytes
    algorithm: str
    digits: int
    period: int


def parse(uri: str) -> Otp:
    """An otpauth://totp/ URI, as pasted into a secret: quotes and whitespace tolerated."""
    uri = uri.strip().strip("﻿\"'").strip()
    parts = urlparse(uri)
    if parts.scheme != "otpauth" or parts.netloc != "totp":
        raise ValueError("not an otpauth://totp/ URI: paste the whole line from the QR code")
    query = {k.lower(): unquote(v[0]) for k, v in parse_qs(parts.query).items()}
    secret = query.get("secret", "").strip().replace(" ", "").upper().rstrip("=")
    if len(secret) < 16:
        raise ValueError("the otpauth URI has no secret")
    try:
        key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    except ValueError as exc:
        raise ValueError("the otpauth secret is not base32") from exc
    # The URI format's default is SHA1, but SimplySign's codes are SHA256: a
    # line without the parameter is Certum's, so default to what Certum uses.
    algorithm = query.get("algorithm", "SHA256").upper().replace("-", "")
    if algorithm not in _ALGORITHMS:
        raise ValueError(f"unsupported TOTP algorithm {algorithm}")
    digits = int(query.get("digits", "6"))
    period = int(query.get("period", "30"))
    # fresh() waits for MIN_LEFT seconds left in a window; a shorter window
    # never has them and the wait would never end.
    if digits not in (6, 7, 8) or not MIN_LEFT + 10 <= period <= 120:
        raise ValueError("unsupported TOTP digits or period")
    return Otp(key=key, algorithm=algorithm, digits=digits, period=period)


def code(otp: Otp, counter: int) -> str:
    digest = hmac.new(otp.key, struct.pack(">Q", counter), _ALGORITHMS[otp.algorithm]).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** otp.digits).zfill(otp.digits)


def fresh(otp: Otp, after: int, *, clock=None, sleep=None) -> tuple[int, str]:
    """The first window later than `after` with MIN_LEFT seconds still to run."""
    clock = clock or time.time
    sleep = sleep or time.sleep
    while True:
        now = clock()
        period = int(now // otp.period)
        left = otp.period - now % otp.period
        if period > after and left >= MIN_LEFT:
            return period, code(otp, period)
        sleep(left + 0.5)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--after", type=int, default=-1)
    args = ap.parse_args(argv)
    try:
        otp = parse(os.environ.get("CERTUM_OTPAUTH", ""))
    except ValueError as exc:
        print(f"CERTUM_OTPAUTH: {exc}", file=sys.stderr)
        return 2
    period, value = fresh(otp, args.after)
    print(f"{period} {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
