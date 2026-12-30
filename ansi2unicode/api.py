# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Public API: convert_file / convert_pdf / convert_docx / convert_text."""

from __future__ import annotations

import os
import re
from pathlib import Path

from ._convert import convert_text, keep_latin_words
from ._documents import convert_docx, convert_file, convert_pdf

__all__ = ["convert_text", "convert_file", "convert_pdf", "convert_docx",
           "FONT_DIR"]

#: Folder with the bundled Bengali fonts (OFL); font_dir= overrides it.
FONT_DIR = str(Path(__file__).parent / "fonts")

_FORMATS = ("pdf", "docx", "epub", "md", "html")


def _check_formats(formats):
    """Normalise a format list: lower-case, stripped, de-duplicated.

    Raises ValueError for an unknown format or an empty list.
    """
    if isinstance(formats, str):
        formats = re.split(r"[,\s]+", formats.strip())
    out = []
    for fmt in formats or ():
        fmt = str(fmt).strip().lower().lstrip(".")
        if fmt == "markdown":
            fmt = "md"
        if not fmt:
            continue
        if fmt not in _FORMATS:
            raise ValueError(f"unknown format: {fmt!r} (use {', '.join(_FORMATS)})")
        if fmt not in out:
            out.append(fmt)
    if not out:
        raise ValueError("no output format given (use pdf, docx, epub, md or html)")
    return tuple(out)


def _keep_latin(words):
    """Context manager: words stay as typed during conversion inside it."""
    return keep_latin_words(words)


def _default_font_dir(font_dir=None):
    return font_dir or os.environ.get("ANSI2UNICODE_FONT_DIR") or FONT_DIR
