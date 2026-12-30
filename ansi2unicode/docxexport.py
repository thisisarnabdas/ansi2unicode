# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Word (.docx) output helpers: embedded-font obfuscation, font names."""

from __future__ import annotations

#: Family name used for converted Bengali text in Word output.
FONT_NAME = "Noto Serif Bengali W94"
#: Family whose 0-9 glyphs are drawn as Bangla digits, for page numbers.
DIGITS_FONT = "Noto Serif Bengali W94 Digits"


def _obfuscate(data: bytes, key: str) -> bytes:
    """Word embedded-font obfuscation: XOR the first 32 bytes with the
    font key GUID (braces/dashes ignored), bytes in reverse order.
    Applying it twice returns the original."""
    raw = bytes.fromhex(key.strip("{}").replace("-", ""))
    out = bytearray(data)
    for i in range(min(32, len(out))):
        out[i] ^= raw[15 - (i % 16)]
    return bytes(out)
