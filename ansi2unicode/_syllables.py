# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Syllable grammar for valid Classic ANSI text.

This module is the executable form of GRAMMAR.md.  It splits valid
ANSI text into syllables with a deterministic parser and converts
each syllable independently.  ``convert_text_syllabic`` is
intended to agree with ``convert_text`` on grammar-valid text;
that equivalence is evidence from the checks actually run
(exhaustive canonical inventory, random valid texts, real-word
and real-document tests), not a proof for every possible text.
See GRAMMAR.md for the conditional argument and its limits.

Valid text here means Classic ANSI key codes plus atoms (spaces,
punctuation, digits, danda).  English mixing (keep_latin words,
⟦...⟧ markers, font separation) is handled by other layers and is
outside this grammar.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from ._convert import ANSI_TO_UNICODE_TABLE, convert_text

__all__ = [
    "Syllable", "SyllableSpec", "SyllableError",
    "parse_ansi_syllables", "convert_text_syllabic",
    "enumerate_canonical_syllables", "exhaustive_check",
    "count_parses", "CONSONANTS", "VOWEL_SIGNS", "NASALS",
    "variant_syllables",
]

#: The 36 consonant units of the layout, in layout order, with
#: their key codes.  ড়/ঢ়/য় are single units (codes o/p/q) and
#: ৎ is its own letter (code r).
CONSONANT_CODES = (
    ("ক", "K"), ("খ", "L"), ("গ", "M"), ("ঘ", "N"), ("ঙ", "O"),
    ("চ", "P"), ("ছ", "Q"), ("জ", "R"), ("ঝ", "S"), ("ঞ", "T"),
    ("ট", "U"), ("ঠ", "V"), ("ড", "W"), ("ঢ", "X"), ("ণ", "Y"),
    ("ত", "Z"), ("থ", "["), ("দ", "`"), ("ধ", "a"), ("ন", "b"),
    ("প", "c"), ("ফ", "d"), ("ব", "e"), ("ভ", "f"), ("ম", "g"),
    ("য", "h"), ("র", "i"), ("ল", "j"), ("শ", "k"), ("ষ", "l"),
    ("স", "m"), ("হ", "n"), ("ড়", "o"), ("ঢ়", "p"), ("য়", "q"),
    ("ৎ", "r"),
)
CONSONANTS = tuple(consonant for consonant, _ in CONSONANT_CODES)
_CODE_OF = dict(CONSONANT_CODES)
#: Dependent vowel signs, including the empty (inherent) sign.
VOWEL_SIGNS = ("", "া", "ি", "ী", "ু", "ূ", "ৃ", "ে", "ৈ", "ো", "ৌ")
#: Post-syllable nasal/visarga/chandrabindu marks, including none.
NASALS = ("", "ং", "ঃ", "ঁ")
INDEPENDENT_VOWELS = ("অ", "আ", "ই", "ঈ", "উ", "ঊ", "ঋ", "এ", "ঐ", "ও", "ঔ")


class SyllableError(ValueError):
    """Raised when text is not valid under the syllable grammar."""


@dataclass(frozen=True)
class Syllable:
    """One segment of ANSI text and its independent conversion."""

    ansi: str
    unicode: str
    kind: str  # 'syllable', 'independent', 'atom', 'digit', 'danda'
    start: int
    end: int


@dataclass(frozen=True)
class SyllableSpec:
    """One canonical syllable from the finite inventory."""

    unicode: str
    ansi: str
    cluster: tuple
    sign: str
    nasal: str
    reph: bool
    kind: str = "syllable"


# --- Token classes ---------------------------------------------------------
# Every code in the single ANSI -> Unicode table falls into exactly
# one class, decided by its Unicode value.  The two context slots
# (bullet, ellipsis) are classified by the parser, not here.

_PRE_VALUES = {"ি", "ে", "ৈ"}
_POST_VALUES = {"া", "ী", "ু", "ূ", "ৃ", "ৗ"}
_NASAL_VALUES = {"ং", "ঃ", "ঁ"}
_INDEPENDENT_CODES = set("ABCDEFGHIJ")
_FUSED_VALUES = {"গু", "শু", "হু", "হৃ"}  # consonant + sign, one glyph
_ATOMS = set(" \t\r\n.,;:!?(){}<>\"'-/=@#%*+")
_BULLET = "•"
_ELLIPSIS = "…"
_REPH = "©"
_BULLET_NG_FIRST = set("কখগঘম")  # bullet ঙ্ only before these


def _classify(code: str) -> str:
    if code in ("†v", "‡v", "†Š", "‡Š"):
        return "pre_two"       # ো / ৌ typed before the cluster
    if code == "Av":
        return "independent"   # আ
    value = ANSI_TO_UNICODE_TABLE[code]
    if code in _INDEPENDENT_CODES:
        return "independent"
    if value in _PRE_VALUES:
        return "pre"
    if value in _POST_VALUES:
        return "post"
    if value in _NASAL_VALUES:
        return "nasal"
    if code == "&":
        return "hasanta"
    if code == _REPH:
        return "reph"
    if value in _FUSED_VALUES:
        return "fused"
    if value.startswith("্"):
        return "phala"         # ্য ্র ্ব ... and ‘ (্তু), ’ (্থ)
    if value.endswith("্"):
        return "half"          # চ্ দ্ ন্ ষ্ স্ ম্
    if code in "0123456789":  # not str.isdigit: ²³¹ are conjuncts
        return "digit"
    if value in ("।", "॥"):
        return "danda"
    if value in ("\u201c", "\u201d", "\u2018", "\u2019"):
        return "atom"
    return "unit"              # consonant or precomposed conjunct


_CODES = sorted(ANSI_TO_UNICODE_TABLE, key=len, reverse=True)
_CLASS = {code: _classify(code) for code in _CODES}


def _tokenize(text: str) -> list[tuple[str, str, int]]:
    """Longest-match tokenization: (code, class, char_offset)."""
    tokens = []
    index = 0
    while index < len(text):
        char = text[index]
        if char in (_BULLET, _ELLIPSIS):
            tokens.append((char, "context", index))
            index += 1
            continue
        for code in _CODES:
            if text.startswith(code, index):
                tokens.append((code, _CLASS[code], index))
                index += len(code)
                break
        else:
            if char in _ATOMS:
                tokens.append((char, "atom", index))
                index += 1
            else:
                raise SyllableError(
                    f"unknown code {char!r} at position {index}")
    return tokens


def _is_unit(token) -> bool:
    return token[1] in ("unit", "fused", "half")


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = _tokenize(text)
        self.pos = 0

    def peek(self, ahead: int = 0):
        index = self.pos + ahead
        if index < len(self.tokens):
            return self.tokens[index]
        return (None, None, len(self.text))

    def take(self):
        token = self.peek()
        self.pos += 1
        return token

    def segment(self, start_token: int, kind: str,
                bullet_ng: bool = False) -> Syllable:
        start = self.tokens[start_token][2]
        end = (self.tokens[self.pos][2] if self.pos < len(self.tokens)
               else len(self.text))
        ansi = self.text[start:end]
        if kind in ("atom",):
            # Quote glyph codes convert; plain atoms pass through.
            unicode = ANSI_TO_UNICODE_TABLE.get(ansi, ansi)
        else:
            # Bullet reading depends only on the following unit
            # (velar/ম -> ঙ্, else ৈ), so a syllable converts
            # independently of its left neighbour.
            unicode = convert_text(ansi)
        return Syllable(ansi, unicode, kind, start, end)

    def parse(self) -> list[Syllable]:
        segments = []
        while self.pos < len(self.tokens):
            segments.append(self.parse_segment(prev_exists=bool(segments)))
        return segments

    def parse_segment(self, prev_exists: bool) -> Syllable:
        code, cls, _ = self.peek()
        if cls in ("atom", "digit", "danda"):
            start = self.pos
            self.take()
            return self.segment(start, cls)
        if cls == "independent":
            return self.parse_independent()
        return self.parse_syllable(prev_exists)

    def parse_independent(self) -> Syllable:
        start = self.pos
        self.take()  # independent vowel (A-J or Av)
        # অ্যা-type: phala/hasanta continuation after the vowel.
        if self.peek()[1] in ("phala", "hasanta"):
            self.parse_continuations(need_unit=False)
            self.parse_post_and_nasal(pre=None)
        elif self.peek()[1] == "post":
            if self.tokens[start][0] != "A":
                # Only অ + dependent sign is a spelling of another
                # independent vowel (Ax = ঈ, Ay = উ); ইা/আী etc.
                # are not valid syllables.
                raise SyllableError(
                    f"dependent sign after independent vowel at "
                    f"{self.peek()[2]}")
            self.take()  # dependent sign after independent vowel
            self.parse_nasals()
        # No pre-base sign after an independent vowel: in Avwg
        # (আমি) the w opens the next syllable (মি), it does not
        # attach to আ.  Allowing it made segmentation ambiguous.
        else:
            self.parse_nasals()
        return self.segment(start, "independent")

    def parse_syllable(self, prev_exists: bool) -> Syllable:
        start = self.pos
        pre = None
        bullet_ng = False
        code, cls, _ = self.peek()
        if cls in ("pre", "pre_two"):
            pre = self.take()[0]
            code, cls, _ = self.peek()
        elif code == _BULLET and not self._bullet_is_ng():
            pre = self.take()[0]  # bullet as ৈ-kar (অবৈধ A•ea)
            code, cls, _ = self.peek()
        # No reph prefix: © is typed after the letter/cluster it
        # sits on, so it is consumed as a continuation of that
        # syllable (সর্বত্র me©Î), never as an opener.
        if code == _BULLET and self._bullet_is_ng():
            bullet_ng = True
            self.take()  # ঙ্ half-form unit, joins the next unit
            if not _is_unit(self.peek()):
                raise SyllableError(
                    f"bullet ঙ্ with no following consonant at "
                    f"{self.peek()[2]}")
            self.take()
            need_unit = False
        elif _is_unit(self.peek()):
            if pre is not None and self.peek()[1] == "fused":
                raise SyllableError(
                    f"pre-base sign before fused glyph at {self.peek()[2]}")
            token = self.take()
            need_unit = token[1] == "half"
        else:
            raise SyllableError(
                f"expected consonant cluster at {self.peek()[2]}, "
                f"found {code!r}")
        fused_sign = self.tokens[start:self.pos] and \
            self.tokens[self.pos - 1][1] == "fused"
        fused_sign = self.parse_continuations(need_unit) or fused_sign
        self.parse_post_and_nasal(pre=pre, fused_sign=fused_sign)
        # One reph per syllable, and no phala glyph twice
        # (K©©, K¨¨, K^^ are not valid spellings).
        seen_phala = set()
        reph_count = 0
        for code, cls, offset in self.tokens[start:self.pos]:
            if cls == "reph":
                reph_count += 1
                if reph_count > 1:
                    raise SyllableError(f"repeated reph at {offset}")
            elif cls == "phala":
                if code in seen_phala:
                    raise SyllableError(
                        f"repeated phala glyph {code!r} at {offset}")
                seen_phala.add(code)
        return self.segment(start, "syllable", bullet_ng=bullet_ng)

    def _bullet_is_ng(self) -> bool:
        """Bullet is ঙ্ only before a unit whose first consonant
        is ক খ গ ঘ ম (শঙ্খ, আকাঙ্ক্ষা); otherwise it is the
        ৈ-kar variant (অবৈধ).  Mirrors the forward converter."""
        nxt = self.peek(1)
        return _is_unit(nxt) and \
            ANSI_TO_UNICODE_TABLE[nxt[0]][:1] in _BULLET_NG_FIRST

    def parse_continuations(self, need_unit: bool) -> bool:
        """Consume cluster continuations; return True if a fused
        sign glyph (‘ ্তু) already supplied the vowel sign."""
        fused_sign = False
        while True:
            code, cls, offset = self.peek()
            if need_unit:
                if code == _BULLET and self._bullet_is_ng():
                    self.take()  # ঙ্ joined unit (ক্ঙ্খ: K&•L)
                    self.take()
                    need_unit = False
                    continue
                if _is_unit(self.peek()) or cls == "phala":
                    token = self.take()
                    need_unit = token[1] == "half"
                    if ANSI_TO_UNICODE_TABLE[token[0]].endswith("ু") \
                            and token[1] == "phala":
                        fused_sign = True  # ‘ ্তু after a half-form
                    continue
                if code == _ELLIPSIS:
                    self.take()  # … as ক্র after a half-form
                    need_unit = False
                    continue
                break  # dead cluster: half-form at syllable end
            if cls == "phala":
                self.take()
                if ANSI_TO_UNICODE_TABLE[code].endswith("ু"):
                    fused_sign = True  # ‘ ্তু carries its sign
                continue
            if cls == "hasanta":
                self.take()
                need_unit = True  # joined unit, or dead at end
                continue
            if cls == "reph":
                # Typed after this cluster, even when ত্র/ক্ষ/a
                # half-form follows (সর্বত্র, কর্মস্থল, পর্যন্ত).
                self.take()
                continue
            if code == "u" and self.peek(1)[1] == "phala":
                self.take()  # চন্দ্রবিন্দু before য-ফলা (প্যাঁচ)
                continue
            break
        return fused_sign

    def parse_post_and_nasal(self, pre, fused_sign: bool = False):
        if self.peek()[0] == "u" and self.peek(1)[0] in ("v", "Š") \
                and not fused_sign and pre in (None, "†", "‡"):
            # Chandrabindu typed before া (Kuv = কাঁ, K¨uv = ক্যাঁ).
            self.take()
            self.take()
            self.parse_nasals()
            return
        code, cls, offset = self.peek()
        if cls == "post" or code == _ELLIPSIS:
            if fused_sign:
                raise SyllableError(
                    f"second vowel sign at {offset}")
            if pre in ("w", "ˆ", "‰", "†v", "‡v", "†Š", "‡Š", _BULLET):
                raise SyllableError(
                    f"vowel sign after pre-base sign at {offset}")
            if pre in ("†", "‡") and code not in ("v", "Š"):
                raise SyllableError(
                    f"only া/ৗ may follow ে-kar at {offset}")
            self.take()  # post sign; … here is ৃ
        if self.peek()[1] == "reph":
            # Reph typed after the vowel sign still belongs to
            # this cluster (ভর্তা fZv©, ধর্মীয় agx©q).
            self.take()
            # A phala may follow it (ধৈর্য্য-type after a sign).
            while self.peek()[1] == "phala":
                self.take()
        self.parse_nasals()

    def parse_nasals(self):
        seen = set()
        while self.peek()[1] == "nasal":
            code = self.take()[0]
            if code in seen:
                raise SyllableError(
                    f"repeated nasal sign {code!r} at {self.peek()[2]}")
            seen.add(code)


def parse_ansi_syllables(text: str) -> list[Syllable]:
    """Split valid ANSI text into syllables (and atoms).

    Raises SyllableError on text outside the grammar: unknown
    codes, orphan vowel signs, repeated signs, and the like.
    """
    if not text:
        return []
    return _Parser(text).parse()


def convert_text_syllabic(text: str) -> str:
    """Convert valid ANSI text syllable by syllable.

    Intended to equal ``convert_text`` on grammar-valid text;
    verified on the exhaustive canonical inventory, random valid
    texts, hand-checked real words, and real-document samples
    (see GRAMMAR.md/report for counts and limits -- this is
    tested scope, not a proof for all texts).  Raises
    SyllableError on invalid text instead of guessing, where
    ``convert_text`` is lenient (e.g. a trailing bullet reads
    as fallback ৈ there, and is an orphan sign here).
    """
    return unicodedata.normalize(
        "NFC", "".join(s.unicode for s in parse_ansi_syllables(text)))


# --- Unique segmentation ---------------------------------------------------
# A boundary between two tokens is allowed only where the next token
# can open a segment and the previous token is not a joiner.  The
# counter below brute-forces every segmentation into substrings that
# each parse as one segment and whose boundaries are all allowed;
# the grammar claims the count is always exactly one.

_JOINER_CLASSES = {"pre", "pre_two", "half", "hasanta"}
_CONTINUATION_CLASSES = {"phala", "post", "nasal"}


def _boundary_allowed(tokens, index: int) -> bool:
    """May a segment boundary fall before tokens[index]?"""
    if index <= 0 or index >= len(tokens):
        return True
    prev_code, prev_cls, _ = tokens[index - 1]
    code, cls, _ = tokens[index]
    if prev_cls in _JOINER_CLASSES:
        # A dead half-form/hasanta at a syllable end does not join
        # a following atom/digit/independent vowel/pre-base sign
        # (K&|wK, š|A, w¤|7); it only joins a following unit.
        if prev_cls in ("half", "hasanta") and cls not in (
                "unit", "fused", "half", "phala") \
                and code != _ELLIPSIS:
            if code == _BULLET and index + 1 < len(tokens) \
                    and _is_unit(tokens[index + 1]) \
                    and ANSI_TO_UNICODE_TABLE[
                        tokens[index + 1][0]][:1] in _BULLET_NG_FIRST:
                return False  # bullet-ঙ্ joins this cluster (š•L)
            return True
        if prev_cls == "half" and index >= 2 \
                and tokens[index - 2][0] == _BULLET:
            return True  # bullet-ঙ্ joined half-form is dead (•¤|K©)
        return False
    if cls in _CONTINUATION_CLASSES:
        return False
    if cls == "reph":
        # Reph is typed after the cluster/sign it sits on, so no
        # boundary before it when a cluster or sign precedes.
        return prev_cls in ("atom", "independent", "digit", "danda",
                            "nasal")
    if prev_cls == "reph":
        # Boundary after reph before the next syllable is the
        # normal case (সর্ব|ত্র me©|Î); a phala after reph still
        # belongs to the reph syllable (ধৈর্য্য).
        return cls != "phala"
    if code == "u" and index + 1 < len(tokens) \
            and tokens[index + 1][1] == "phala":
        return False  # chandrabindu before য-ফলা stays inside
    return True


def count_parses(text: str, limit: int = 2) -> int:
    """Number of grammar-valid segmentations of ``text`` (capped)."""
    tokens = _tokenize(text)
    memo: dict[int, int] = {}

    def parses_from(index: int) -> int:
        if index == len(tokens):
            return 1
        if index in memo:
            return memo[index]
        total = 0
        start_char = tokens[index][2]
        for end in range(index + 1, len(tokens) + 1):
            if not _boundary_allowed(tokens, end):
                continue
            end_char = (tokens[end][2] if end < len(tokens)
                        else len(text))
            piece = text[start_char:end_char]
            try:
                segments = _Parser(piece).parse()
            except SyllableError:
                continue
            if len(segments) != 1 or segments[0].ansi != piece:
                continue
            total += parses_from(end)
            if total >= limit:
                break
        memo[index] = min(total, limit)
        return memo[index]

    return parses_from(0)


# --- Canonical syllable inventory ------------------------------------------
# Forward direction only: a canonical syllable is an abstract
# (reph, cluster, sign, nasal) tuple, its expected Unicode is built
# by construction, and its ANSI spelling is generated by the
# grammar's explicit spelling rules: consonant codes joined by
# hasanta (&), reph (©) after the first consonant code, pre-base
# sign code before the cluster, post sign code after it.  Variant
# glyph spellings (precomposed conjuncts, phala, half-forms, fused
# glyphs, variant sign codes) are enumerated separately below.

_SIGN_SPELLING = {
    # sign: (code before cluster, code after cluster)
    "": ("", ""), "া": ("", "v"), "ি": ("w", ""), "ী": ("", "x"),
    "ু": ("", "y"), "ূ": ("", "~"), "ৃ": ("", "…"),
    "ে": ("†", ""), "ৈ": ("ˆ", ""), "ো": ("†", "v"), "ৌ": ("†", "Š"),
}
_NASAL_SPELLING = {"": "", "ং": "s", "ঃ": "t", "ঁ": "u"}


def _spell(cluster, sign, nasal, reph) -> str:
    before, after = _SIGN_SPELLING[sign]
    codes = [_CODE_OF[consonant] for consonant in cluster]
    body = codes[0] + ("©" if reph else "")
    for code in codes[1:]:
        body += "&" + code
    return before + body + after + _NASAL_SPELLING[nasal]


def _clusters(max_cluster: int):
    """Consonant clusters of the canonical inventory.

    Length 1: every consonant.  Length 2-3: every sequence whose
    first consonant is not র (র্ + cluster is the reph dimension,
    enumerated separately).  The bound is stated in GRAMMAR.md;
    longer clusters are continuations of these by the same rules.
    """
    for consonant in CONSONANTS:
        yield (consonant,)
    if max_cluster >= 2:
        for first in CONSONANTS:
            if first == "র":
                continue
            for second in CONSONANTS:
                yield (first, second)
    if max_cluster >= 3:
        for first in CONSONANTS:
            if first == "র":
                continue
            for second in CONSONANTS:
                for third in CONSONANTS:
                    yield (first, second, third)


def enumerate_canonical_syllables(max_cluster: int = 3):
    """Yield every canonical syllable spec in the finite inventory.

    A canonical syllable is: optional reph, a cluster of up to
    ``max_cluster`` consonants, one vowel sign (or inherent), and
    one nasal mark (or none).  Expected Unicode is constructed
    from the components; ANSI is the explicit grammar spelling.
    """
    for cluster in _clusters(max_cluster):
        base = "্".join(cluster)
        for reph in (False, True):
            for sign in VOWEL_SIGNS:
                for nasal in NASALS:
                    unicode = ("র্" if reph else "") + base + sign + nasal
                    yield SyllableSpec(
                        unicode=unicode,
                        ansi=_spell(cluster, sign, nasal, reph),
                        cluster=cluster, sign=sign, nasal=nasal,
                        reph=reph)


def variant_syllables():
    """Yield (ansi, expected_unicode) for every variant glyph
    spelling in the table, in a minimal syllable context.

    Precomposed conjuncts, half-forms, phala glyphs, fused
    consonant+sign glyphs, and variant sign codes each appear;
    expected Unicode is built from the table value plus context.
    """
    from ._convert import _CONJUNCT_GLYPHS, _HALF_FORMS, _PHALA_GLYPHS
    for code, value in _CONJUNCT_GLYPHS.items():
        if value in ("ি", "ে", "ৈ"):      # pre-base sign variants
            yield code + "K", "ক" + value
        elif value in ("া", "ী", "ু", "ূ", "ৃ", "ৗ"):
            yield "K" + code, "ক" + value
        elif value in _FUSED_VALUES:       # গু শু হু হৃ: sign included
            yield code, value
        else:                              # precomposed conjunct
            value = unicodedata.normalize("NFC", value)
            yield code, value
            yield "w" + code, value + "ি"
            yield code + "v", value + "া"
    for code, value in _HALF_FORMS.items():
        if value.endswith("্"):
            yield code + "K", value + "ক"
        else:  # subjoined ক/প slots read as the plain consonant
            yield code, value
    for code, value in _PHALA_GLYPHS.items():
        if code == "&":
            yield "K&K", "ক্ক"
        elif value.startswith("্"):
            yield "K" + code, "ক" + value
        else:  # Œ ক্র after a half-form; alone it is the cluster
            yield code, value
    # Context slots in each of their readings.
    yield "•`", "দৈ"        # bullet as ৈ-kar before non-velar
    yield "•L", "ঙ্খ"       # bullet as ঙ্ before খ
    yield "i¨", "র\u200d্য"  # র letter + য-ফলা, with ZWJ
    yield "K…", "কৃ"        # ellipsis as ৃ after a consonant
    yield "¯…", "স্ক্র"      # ellipsis as ক্র after a half-form
    yield "Av", "আ"
    yield "†vK", "কো"
    yield "†ŠK", "কৌ"


def exhaustive_check(max_cluster: int = 3, limit: int | None = None):
    """Test every canonical syllable, forward direction only.

    Default ``max_cluster=3`` matches
    ``enumerate_canonical_syllables`` (the full 4,105,728
    inventory; several minutes).  The test suite passes
    ``max_cluster=2`` explicitly for speed.  For each syllable:
    convert_text and the syllable parser must both produce the
    constructed Unicode, and the parser must recover the
    canonical syllable as exactly one segment spanning the
    whole ANSI spelling (segment.ansi == spec.ansi).

    Returns (total, failures) with the first few mismatches.
    """
    total = 0
    failures = []
    for spec in enumerate_canonical_syllables(max_cluster):
        total += 1
        forward = convert_text(spec.ansi)
        segments = parse_ansi_syllables(spec.ansi)
        ok = (forward == spec.unicode
              and len(segments) == 1
              and segments[0].unicode == spec.unicode
              and segments[0].ansi == spec.ansi
              and segments[0].kind == "syllable"
              and segments[0].start == 0
              and segments[0].end == len(spec.ansi))
        if not ok and len(failures) < 20:
            failures.append((spec, forward,
                             [s.ansi for s in segments]))
        if limit is not None and total >= limit:
            break
    return total, failures
