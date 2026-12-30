# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Safe reading of legacy text files.

Classic ANSI text files are usually Windows-1252 bytes (the ANSI
codes live in the Latin-1 range); newer files are UTF-8.  Reading a
cp1252 file as UTF-8 either fails or, with surrogateescape, turns
every high byte into a surrogate that conversion passes through
mangled.  ``decode_legacy_bytes`` checks, in order:

1. byte-order marks (UTF-8 / UTF-16 / UTF-32),
2. NUL-byte pattern of BOM-less UTF-16,
3. strict UTF-8,
4. strict Windows-1252,
5. Latin-1 as the lossless last resort (every byte maps to the
   code point of the same value, so no character is ever lost;
   this covers the five bytes cp1252 leaves undefined).

One ambiguity needs a heuristic: some cp1252 byte pairs are also
valid UTF-8 (``Ø©`` = bytes D8 A9 = Arabic U+0629), and a legacy
ANSI file full of reph/conjunct codes would decode as Arabic
gibberish.  Within this library's scope (Bangla + English), UTF-8
that decodes to letters of other scripts while the cp1252 reading
is plain Latin-1-range codes is treated as cp1252.  Pass
``encoding=`` to force a reading.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["decode_legacy_bytes", "read_legacy_text"]


def _suspicious_script(text: str) -> bool:
    """Letters outside Latin/Bengali: a sign cp1252 bytes were
    misread as UTF-8 (e.g. D8 A9 -> Arabic)."""
    for char in text:
        code = ord(char)
        if 0x0370 <= code <= 0x1FFF and not 0x0980 <= code <= 0x09FF \
                and char.isalpha():
            return True
    return False


def decode_legacy_bytes(data: bytes,
                        encoding: str | None = None) -> tuple[str, str]:
    """Decode ``data``; return ``(text, encoding_name)``."""
    if encoding:
        return data.decode(encoding), encoding
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return data.decode("utf-32"), "utf-32"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    if len(data) >= 4 and b"\x00" in data:
        even_nuls = sum(1 for i in range(0, len(data), 2)
                        if data[i] == 0)
        odd_nuls = sum(1 for i in range(1, len(data), 2)
                       if data[i] == 0)
        pairs = len(data) // 2
        # BOM-less UTF-16: most ASCII-range chars carry a NUL half.
        if odd_nuls > pairs * 0.3 and even_nuls == 0:
            try:
                return data.decode("utf-16-le"), "utf-16-le"
            except UnicodeDecodeError:
                pass
        if even_nuls > pairs * 0.3 and odd_nuls == 0:
            try:
                return data.decode("utf-16-be"), "utf-16-be"
            except UnicodeDecodeError:
                pass
    try:
        text = data.decode("utf-8")
        if _suspicious_script(text):
            try:
                legacy = data.decode("cp1252")
            except UnicodeDecodeError:
                legacy = data.decode("latin-1")
            return legacy, "cp1252"
        return text, "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def read_legacy_text(path, encoding: str | None = None) -> tuple[str, str]:
    """Read a text file with encoding detection.

    Returns ``(text, encoding_name)``; no character is lost.
    """
    return decode_legacy_bytes(Path(path).read_bytes(), encoding)
