# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Problem reporting: flag, never silently guess.

Conversion itself stays backwards compatible (unknown codes pass
through unchanged), but callers can ask for diagnostics:

>>> text, problems = convert_text_with_diagnostics("Kvv")
>>> [p.kind for p in problems]
['repeated_vowel_sign']

Kinds: ``unknown_code`` (a character with no Classic ANSI mapping),
``repeated_vowel_sign`` (two dependent vowel signs on one syllable),
``orphan_vowel_sign`` (a dependent vowel sign with no consonant),
and ``unclosed_marker`` / ``stray_marker`` (``⟦ ⟧`` misuse).
``position`` is the index in the input for unknown/marker problems
and in the converted output for structural (repeated/orphan)
problems.
"""

from __future__ import annotations

from dataclasses import dataclass

from ._convert import ANSI_TO_UNICODE_TABLE, convert_text
from ._markers import CLOSE, OPEN

__all__ = [
    "Diagnostic",
    "convert_text_with_diagnostics",
    "diagnose_ansi",
]

_VOWEL_SIGNS = set("ািীুূৃেৈোৌ")
# Bengali consonants incl. nukta forms and ৎ; a vowel sign directly
# after one of these (or after a hasanta cluster ending in one) is
# attached, anywhere else it is an orphan.
_CONSONANTS = set("কখগঘঙচছজঝঞটঠডঢণতথদধনপফবভমযরলশষসহড়ঢ়য়ৎ")
# Punctuation that legitimately passes through forward conversion.
_PASS_THROUGH = set(" \t\r\n.,;:!?()[]{}\"'“”‘’—–-…•·/\\|@#%*+=<>~`$^&_")
_KNOWN_CODES = set(ANSI_TO_UNICODE_TABLE) | {"•", "…", OPEN, CLOSE}


@dataclass(frozen=True)
class Diagnostic:
    """One flagged problem. ``char`` is the offending character."""

    kind: str
    position: int
    char: str
    message: str

    def __str__(self) -> str:
        return (f"{self.kind} at {self.position}: {self.char!r} "
                f"({self.message})")


def _structural_problems(text: str) -> list[Diagnostic]:
    """Repeated / orphan dependent vowel signs in Unicode text."""
    problems = []
    for index, char in enumerate(text):
        if char not in _VOWEL_SIGNS:
            continue
        previous = text[index - 1] if index else ""
        if previous in _VOWEL_SIGNS:
            problems.append(Diagnostic(
                "repeated_vowel_sign", index, char,
                "second vowel sign on one syllable"))
        elif previous not in _CONSONANTS and previous != "্":
            problems.append(Diagnostic(
                "orphan_vowel_sign", index, char,
                "vowel sign with no consonant"))
    return problems


def diagnose_ansi(text: str, *, keep_latin=()) -> list[Diagnostic]:
    """Flag problems in ANSI input and in its converted output."""
    problems: list[Diagnostic] = []
    # Marker spans are English: their contents are not ANSI codes.
    masked = list(text)
    index = 0
    while index < len(text):
        if text[index] == OPEN:
            end = text.find(CLOSE, index + 1)
            if end == -1:
                problems.append(Diagnostic(
                    "unclosed_marker", index, OPEN,
                    "⟦ without closing ⟧; rest treated as English"))
                end = len(text) - 1
            for at in range(index, end + 1):
                masked[at] = " "
            index = end + 1
        elif text[index] == CLOSE:
            problems.append(Diagnostic(
                "stray_marker", index, CLOSE, "⟧ without opening ⟦"))
            index += 1
        else:
            index += 1
    kept = set()
    for word in keep_latin:
        start = text.find(word)
        while word and start != -1:
            kept.update(range(start, start + len(word)))
            start = text.find(word, start + 1)
    for index, char in enumerate(masked):
        if index in kept or char in _KNOWN_CODES \
                or char in _PASS_THROUGH:
            continue
        if "ঀ" <= char <= "৿":
            continue  # already Unicode; passes through
        if char.isascii() and char.isprintable():
            continue  # ASCII letters/digits are key codes or English
        problems.append(Diagnostic(
            "unknown_code", index, char,
            "no SutonnyMJ mapping; passed through unchanged"))
    problems.extend(
        _structural_problems(convert_text(text, keep_latin=keep_latin)))
    return sorted(problems, key=lambda p: (p.position, p.kind))


def convert_text_with_diagnostics(text: str, *, keep_latin=()):
    """Forward conversion plus diagnostics: ``(unicode, [Diagnostic])``."""
    return (convert_text(text, keep_latin=keep_latin),
            diagnose_ansi(text, keep_latin=keep_latin))
