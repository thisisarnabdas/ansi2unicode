# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""English separation markers: ``⟦...⟧`` spans are never converted.

Text inside ``⟦ ⟧`` is protected before conversion and restored
afterwards, markers removed.  This is the plain-text counterpart of
font-name separation in Word/PDF files: only the Classic ANSI
parts outside the markers are converted.
"""

from __future__ import annotations

OPEN = "⟦"
CLOSE = "⟧"


def protect_marked(text: str):
    """Replace ``⟦...⟧`` spans with private-use placeholders.

    Returns ``(text, {placeholder: original}, problems)`` where
    ``problems`` is a list of ``(kind, position)`` for an unclosed
    ``⟦`` (the rest of the text is protected, and reported, never
    silently guessed at) or a stray ``⟧`` (left as typed).
    """
    if OPEN not in text and CLOSE not in text:
        return text, {}, []
    protected: dict[str, str] = {}
    problems: list[tuple[str, int]] = []
    out: list[str] = []
    index = 0
    length = len(text)
    next_code = 0xE200
    while index < length:
        open_pos = text.find(OPEN, index)
        close_pos = text.find(CLOSE, index)
        if open_pos == -1 and close_pos == -1:
            out.append(text[index:])
            break
        if open_pos != -1 and (close_pos == -1 or open_pos < close_pos):
            if open_pos > index:
                out.append(text[index:open_pos])
            end = text.find(CLOSE, open_pos + 1)
            if end == -1:
                problems.append(("unclosed_marker", open_pos))
                span, index = text[open_pos + 1:], length
            else:
                span, index = text[open_pos + 1:end], end + 1
            while True:
                placeholder = chr(next_code)
                next_code += 1
                if placeholder not in text and placeholder not in protected:
                    break
            protected[placeholder] = span
            out.append(placeholder)
        else:
            if close_pos > index:
                out.append(text[index:close_pos])
            problems.append(("stray_marker", close_pos))
            out.append(CLOSE)
            index = close_pos + 1
    return "".join(out), protected, problems


def restore_marked(text: str, protected: dict[str, str]) -> str:
    if not protected:
        return text
    for placeholder, span in protected.items():
        text = text.replace(placeholder, span)
    return text
