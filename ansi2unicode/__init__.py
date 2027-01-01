# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""ansi2unicode: Bangla Classic ANSI -> Unicode.

Forward only: Classic ANSI -> Unicode.

Text and documents: convert_text, convert_file, convert_pdf,
convert_docx.  Syllable grammar: parse_ansi_syllables,
convert_text_syllabic, count_parses, enumerate_canonical_syllables,
variant_syllables, exhaustive_check (see GRAMMAR.md).
Diagnostics: convert_text_with_diagnostics, diagnose_ansi.
Legacy text input: decode_legacy_bytes, read_legacy_text.
English separation: font names in documents, keep_latin words, or
⟦...⟧ markers in plain text.
"""

from ._convert import ANSI_TO_UNICODE_TABLE, convert_text
from ._diagnostics import (
    Diagnostic,
    convert_text_with_diagnostics,
    diagnose_ansi,
)
from ._documents import convert_docx, convert_file, convert_pdf
from ._encoding import decode_legacy_bytes, read_legacy_text
from ._syllables import (
    Syllable,
    SyllableError,
    SyllableSpec,
    convert_text_syllabic,
    count_parses,
    enumerate_canonical_syllables,
    exhaustive_check,
    parse_ansi_syllables,
    variant_syllables,
)

__all__ = [
    "convert_text", "convert_file", "convert_pdf", "convert_docx",
    "ANSI_TO_UNICODE_TABLE",
    "Diagnostic", "convert_text_with_diagnostics", "diagnose_ansi",
    "decode_legacy_bytes", "read_legacy_text",
    "Syllable", "SyllableError", "SyllableSpec",
    "parse_ansi_syllables", "convert_text_syllabic", "count_parses",
    "enumerate_canonical_syllables", "variant_syllables",
    "exhaustive_check",
]
__version__ = "1.2"
