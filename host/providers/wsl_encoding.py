import re

# Two Latin letters, or a line end, in UTF-16LE: every wsl.exe message has one.
_UTF16_RUN = re.compile(rb"(?:[\t\r\n\x20-\x7e]\x00){2}")
_CONTROL = re.compile(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]")


def decode_wsl(data: bytes) -> str:
    """wsl.exe meta commands emit UTF-16LE (NUL-interleaved); command
    passthrough emits UTF-8. Detect the former by embedded NUL bytes."""
    if not data:
        return ""
    if b"\x00" in data:
        text = data.decode("utf-16-le", "replace")
    else:
        text = data.decode("utf-8", "replace")
    return text.replace("\r\n", "\n").strip("\n").strip("\x00")


def decode_passthrough(data: bytes) -> str:
    """Output of a command run in the VM through wsl.exe. The command writes
    UTF-8; wsl.exe adds its own warnings and errors to the same stream in
    UTF-16LE, so each part is decoded as what it is."""
    out = []
    at = 0
    while run := _UTF16_RUN.search(data, at):
        head = data[at:run.start()]
        start = _utf16_start(head)
        end = data.find(b"\n\x00", run.start()) + 2
        if end < 2:
            end = len(data)
        out.append(head[:start].decode("utf-8", "replace"))
        # Apart from the head, so a wrong guess there never garbles the run.
        out.append((head[start:].decode("utf-16-le", "replace")
                    + data[run.start():end].decode("utf-16-le", "replace"))
                   .replace("\r\n", "\n"))
        at = end
    out.append(data[at:].decode("utf-8", "replace"))
    return "".join(out)


def _utf16_start(head: bytes) -> int:
    """Where wsl.exe's message begins in the bytes before its first sure run:
    a message in Chinese or Russian starts before any Latin letter."""
    start = at = 0
    for line in head.split(b"\n"):
        if not _is_text(line):
            return start
        at += len(line) + 1
        # An odd distance to the run means this "\n" is half of a character.
        if (len(head) - at) % 2 == 0:
            start = at
    return len(head)


def _is_text(line: bytes) -> bool:
    if _CONTROL.search(line):
        return False
    try:
        line.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True
