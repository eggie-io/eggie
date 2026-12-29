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
    UTF-16LE, so each line is decoded as what it is."""
    if b"\x00" not in data:
        return data.decode("utf-8", "replace")
    out = []
    while data:
        end = data.find(b"\n") + 1 or len(data)
        if _is_utf16(data[:end + 1]):
            # On even offsets only: "\n" and NUL can also meet across two characters.
            end = next((i + 2 for i in range(0, len(data), 2)
                        if data[i:i + 2] == b"\n\x00"), len(data))
            out.append(data[:end].decode("utf-16-le", "replace").replace("\r\n", "\n"))
        else:
            out.append(data[:end].decode("utf-8", "replace"))
        data = data[end:]
    return "".join(out)


def _is_utf16(line: bytes) -> bool:
    # `line` includes the byte after its "\n", which is NUL in UTF-16LE.
    if b"\x00" in line:
        return True
    # Chinese or Japanese text has no NULs up to its first space or Latin letter.
    try:
        line.partition(b"\n")[0].decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False
