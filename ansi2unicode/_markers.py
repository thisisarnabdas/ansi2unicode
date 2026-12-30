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
    protected: dict[str, str] = {}
    problems: list[tuple[str, int]] = []
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == OPEN:
            end = text.find(CLOSE, index + 1)
            if end == -1:
                problems.append(("unclosed_marker", index))
                span, index = text[index + 1:], len(text)
            else:
                span, index = text[index + 1:end], end + 1
            code = 0xE200
            while chr(code) in text or chr(code) in protected:
                code += 1
            placeholder = chr(code)
            protected[placeholder] = span
            out.append(placeholder)
        elif char == CLOSE:
            problems.append(("stray_marker", index))
            out.append(char)
            index += 1
        else:
            out.append(char)
            index += 1
    return "".join(out), protected, problems


def restore_marked(text: str, protected: dict[str, str]) -> str:
    for placeholder, span in protected.items():
        text = text.replace(placeholder, span)
    return text
