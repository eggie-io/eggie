import pytest

from host.providers.wsl_encoding import decode_passthrough, decode_wsl


def test_decodes_utf16le_meta_output():
    raw = "Ubuntu\r\ndocker-desktop\r\n".encode("utf-16-le")
    assert decode_wsl(raw) == "Ubuntu\ndocker-desktop"


def test_decodes_plain_utf8_passthrough():
    assert decode_wsl(b"HELLO-world\n") == "HELLO-world"


def test_empty_bytes_give_empty_string():
    assert decode_wsl(b"") == ""


def test_a_commands_own_output_after_a_wsl_warning_stays_readable():
    raw = ("wsl: A localhost proxy was detected.\r\n".encode("utf-16-le")
           + "bash: café: not found\nsecond line\n".encode())
    assert decode_passthrough(raw) == (
        "wsl: A localhost proxy was detected.\nbash: café: not found\nsecond line\n")


# 上 is U+4E0A and 一 is U+4E00: bytes that look like a line end and a NUL.
@pytest.mark.parametrize("text", [
    "Время ожидания операции истекло.\r\nКод ошибки: Wsl/Service/0x800705b4\r\n",
    "操作超时，以上另一个。\r\n错误代码: Wsl/Service/0x800705b4\r\n",
])
def test_a_wsl_error_in_another_language_is_decoded_whole(text):
    assert decode_passthrough(text.encode("utf-16-le")) == text.replace("\r\n", "\n")
