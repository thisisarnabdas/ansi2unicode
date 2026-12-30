# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forward-conversion table correction: ``o``/``p``/``r``/``q`` row.

Classic ANSI does have a glyph for ৎ (khanda ta): key code ``r`` (0x72).
The nukta/khanda row of the Classic ANSI layout, in order, is::

    o = ড়    p = ঢ়    r = ৎ    q = য়

The forward converter in ansi2unicode currently has this row
wrong: ``p`` maps to ড় (duplicating ``o``, which is correct) and
``r`` maps to ঢ়, so every ৎ in a real document reads back as ঢ়
(উৎসব ``Drme`` -> উঢ়সব) and every ঢ় reads back as ড় (আষাঢ়
``Avlvp`` -> আষাড়).  Sample aggregate counts: ``o`` 3,336,
``p`` 4, ``r`` 568 -- i.e. 568 khanda ta currently misread as ঢ়.

The real fix is two table entries in the forward converter
(``_convert.py``, ``_CONSONANTS``)::

    "o": "ড়", "p": "ঢ়", "r": "ৎ", "q": "য়"

(``o`` already maps to ড়, via a later table; moving it into
``_CONSONANTS`` alongside the others is cosmetic.)  With ``r`` in
``_CONSONANTS``, ৎ joins ``_CONSONANT_SET``, so pre-base vowel-sign
reordering and reph attachment (ভর্ৎসনা ``fr©mbv``) work natively.

This module is the stopgap wrapper for use until that table fix
lands in the merged ansi2unicode library: it substitutes private-use
placeholders for ``p``/``r`` before calling the existing forward
``convert_text`` and restores ঢ়/ৎ afterwards.  One ordering detail:
a pre-base sign code (ি ``w``, ে ``†``/``‡``, ৈ ``ˆ``/``‰``)
immediately before ``p``/``r`` belongs to that cluster (ঢ়ি =
``wp``); a placeholder is not a consonant to the forward reorder
pass, so the wrapper swaps sign and placeholder into logical order
first.  Reph (``©``) after a placeholder needs no help: the forward
walk-back treats the placeholder as the cluster consonant, so
``fr©mbv`` -> ভর্ৎসনা.

Superseded rule: an earlier version of this patch rewrote ANSI
``Z&`` (ত + hasanta) to ৎ, on the wrong assumption that Classic ANSI
has no ৎ glyph.  It does (``r``), so that rule is withdrawn:
``Z&`` stays ত্.  ANSI files that already contain ত্ where ৎ was
meant cannot be told apart from genuine ত্ by the converter;
fixing those is dictionary-based spell-check territory, not a
conversion rule.  The old function names are kept as deprecated
aliases with the new semantics.
"""

from __future__ import annotations

import re

__all__ = [
    "TABLE_FIX",
    "convert_text_fixed",
    "table_fix_placeholders",
    # Deprecated aliases (Z& rule withdrawn; see module docstring).
    "convert_text_with_khanda_ta",
    "khanda_ta_placeholders",
]

# The corrected row, for the converter-library merge to apply
# verbatim to its forward table.
TABLE_FIX = {"o": "ড়", "p": "ঢ়", "r": "ৎ", "q": "য়"}

# Codes the stopgap wrapper must substitute.  ``o`` (ড়) and ``q``
# (য়) are already correct in the forward table and pass through.
_SUBSTITUTE = {"p": "ঢ়", "r": "ৎ"}

# Pre-base vowel-sign codes: ি, ে (initial/medial), ৈ (initial/medial).
_PRE_BASE_CODES = "w\u2020\u2021\u02c6\u2030"


def _unused_placeholder(text: str, start: int = 0xE001) -> str:
    """A private-use char absent from ``text`` (forward uses U+E000)."""
    code = start
    while chr(code) in text:
        code += 1
    return chr(code)


def table_fix_placeholders(text: str):
    """Replace ``p``/``r`` with placeholders for the forward pass.

    Returns ``(text_with_placeholders, {placeholder: unicode})``.
    Feed the text through the forward converter, then replace each
    placeholder with its Unicode value.  Apply after keep_latin
    protection, so a kept Latin word containing ``p``/``r`` is
    untouched.  This is only the stopgap; the merged library should
    fix the table entries instead (see module docstring).
    """
    placeholders: dict[str, str] = {}
    for code, unicode_char in _SUBSTITUTE.items():
        if code not in text:
            continue
        placeholder = _unused_placeholder(
            text + "".join(placeholders))
        placeholders[placeholder] = unicode_char
        # Pre-base sign typed before this cluster: swap into logical
        # order so the forward reorder pass (which does not know the
        # placeholder is a consonant) leaves ি/ে/ৈ after it.
        text = re.sub(
            r"([" + re.escape(_PRE_BASE_CODES) + r"])" + code,
            placeholder + r"\1",
            text,
        )
        text = text.replace(code, placeholder)
    return text, placeholders


def convert_text_fixed(text: str, *, keep_latin=(), _convert=None) -> str:
    """Forward ANSI -> Unicode with the ``p``/``r`` table correction.

    ``_convert`` is the existing forward ``convert_text``; when
    omitted it is imported from the installed/read-only ``converter``
    package.  In the merged ansi2unicode library, fix the table entries
    (``TABLE_FIX``) and drop this wrapper.
    """
    if not text:
        return ""
    if _convert is None:
        from ansi2unicode import convert_text as _convert  # read-only use
    # Protect keep_latin words first, exactly as convert_text does, so
    # p/r inside a kept English word is never rewritten.
    protected: dict[str, str] = {}
    for word in sorted(set(keep_latin), key=len, reverse=True):
        if word and word in text:
            token = _unused_placeholder(text + "".join(protected),
                                        start=0xE100 + len(protected))
            protected[token] = word
            text = text.replace(word, token)
    text, placeholders = table_fix_placeholders(text)
    result = _convert(text)
    for placeholder, unicode_char in placeholders.items():
        result = result.replace(placeholder, unicode_char)
    for token, word in protected.items():
        result = result.replace(token, word)
    return result


def khanda_ta_placeholders(text: str, *, strict: bool = False):
    """Deprecated: the Z& -> ৎ rule is withdrawn (ৎ is code ``r``).

    Kept for call-site compatibility; now returns the table-fix
    placeholders as ``(text, {placeholder: unicode})``.  ``strict``
    is accepted and ignored.  ``Z&`` is left as ত্.
    """
    return table_fix_placeholders(text)


def convert_text_with_khanda_ta(text: str, *, keep_latin=(),
                                strict: bool = False, _convert=None) -> str:
    """Deprecated alias for :func:`convert_text_fixed`.

    Semantics changed: this no longer rewrites ``Z&`` to ৎ (that rule
    rested on the wrong premise that Classic ANSI has no ৎ glyph; it
    does, code ``r``).  It now applies the ``p``/``r`` table
    correction.  ``strict`` is accepted and ignored.
    """
    return convert_text_fixed(text, keep_latin=keep_latin,
                              _convert=_convert)
