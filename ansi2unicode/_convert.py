# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""ANSI Bangla (Classic ANSI key codes) to Unicode Bengali conversion.

Clean-room implementation written from the public README description and
black-box test expectations of the reference project, plus the standard
Classic ANSI layout correspondences needed for interoperability.
"""

from __future__ import annotations

import unicodedata

__all__ = ["convert_text", "ANSI_TO_UNICODE_TABLE"]

# --- Glyph table -----------------------------------------------------------
# Keys are Classic ANSI key codes (Latin-1 range); values are Unicode Bengali.
# The layout runs in Bengali alphabetical order across the ASCII letters:
# independent vowels, then consonants, then dependent signs.

_INDEPENDENT_VOWELS = {
    "A": "অ", "B": "ই", "C": "ঈ", "D": "উ", "E": "ঊ",
    "F": "ঋ", "G": "এ", "H": "ঐ", "I": "ও", "J": "ঔ",
}

_CONSONANTS = {
    "K": "ক", "L": "খ", "M": "গ", "N": "ঘ", "O": "ঙ",
    "P": "চ", "Q": "ছ", "R": "জ", "S": "ঝ", "T": "ঞ",
    "U": "ট", "V": "ঠ", "W": "ড", "X": "ঢ", "Y": "ণ",
    "Z": "ত", "[": "থ", "`": "দ", "a": "ধ", "b": "ন",
    "c": "প", "d": "ফ", "e": "ব", "f": "ভ", "g": "ম",
    "h": "য", "i": "র", "j": "ল", "k": "শ", "l": "ষ",
    "m": "স", "n": "হ", "o": "ড়", "p": "ঢ়", "q": "য়", "r": "ৎ",
}

_SIGNS = {
    "s": "ং", "t": "ঃ", "u": "ঁ",
    "v": "া", "w": "ি", "x": "ী", "y": "ু", "z": "ু",  # z: ু variant glyph
    "\u2013": "ু",  # en-dash slot: ু variant in Classic ANSI runs
    "|": "।", "\\": "॥",
}

_DIGITS = {str(d): chr(0x09E6 + d) for d in range(10)}

# Quote glyph slots in Classic ANSI runs.
_PUNCTUATION = {
    "\u00d2": "\u201c", "\u00d3": "\u201d",
    "\u00d4": "\u2018", "\u00d5": "\u2019",
}

# Precomposed conjunct / half-form / phala glyphs in the Latin-1 slots.
# Factual Classic ANSI layout correspondences, grouped by shape class.
_HALF_FORMS = {
    "\u201d": "\u099a\u09cd",  # half ca
    "\u02dc": "\u09a6\u09cd", "\u2122": "\u09a6\u09cd",  # half da
    "\u0161": "\u09a8\u09cd", "\u203a": "\u09a8\u09cd",  # half na
    "\u00ae": "\u09b7\u09cd",  # half ssa
    "\u00af": "\u09b8\u09cd",  # half sa
    "\u00a4": "\u09ae\u09cd",  # half ma
    "\u2025": "\u0995",         # ka variant slot
    "\u00fa": "\u09aa",         # pa half-form slot, reads as pa
}
_PHALA_GLYPHS = {
    "\u00a8": "\u09cd\u09af",                    # ya-phala
    "\u00aa": "\u09cd\u09b0", "\u00ab": "\u09cd\u09b0", "\u00d6": "\u09cd\u09b0",  # ra-phala
    "\u00e8": "\u09cd\u09a3",                    # retroflex na-phala
    "\u0153": "\u09cd\u09a8",                    # dental na-phala
    "\u00a1": "\u09cd\u09ac", "\u00a6": "\u09cd\u09ac", "\u0178": "\u09cd\u09ac", "^": "\u09cd\u09ac",  # ba-phala
    "\u00a5": "\u09cd\u09ae", "\u00a7": "\u09cd\u09ae",  # ma-phala
    "\u00ac": "\u09cd\u09b2", "\u00f8": "\u09cd\u09b2",  # la-phala
    "\u00a2": "\u09cd\u09ad",                    # bha-phala
    "\u00a3": "\u09cd\u09ad\u09cd\u09b0",       # bhra-phala
    "\u00bf": "\u09cd\u09a4\u09cd\u09b0",       # tra-phala
    "\u2018": "\u09cd\u09a4\u09c1",              # tu-phala
    "\u2019": "\u09cd\u09a5",                    # tha-phala
    "\u2014": "\u09cd\u09a4",                    # ta-phala
    "\u0152": "\u09cd\u0995\u09cd\u09b0",  # subjoined kra
    "\u00cd": "\u09cd\u09a4",              # subjoined ta
    "\u2039": "\u09cd\u0995",              # subjoined ka
    "&": "\u09cd",                                 # hasanta
}
_CONJUNCT_GLYPHS = {
    "\u00ff": "\u0995\u09cd\u09b7", "\u00b6": "\u0995\u09cd\u09b7",  # ksha
    "\u00b0": "\u0995\u09cd\u0995", "\u00b1": "\u0995\u09cd\u099f",
    "\u00b3": "\u0995\u09cd\u09a4", "\u00b4": "\u0995\u09cd\u09ae",
    "\u00b5": "\u0995\u09cd\u09b0", "\u00b7": "\u0995\u09cd\u09b8",
    "\u00b2": "\u0995\u09cd\u09b7\u09cd\u09ae",  # kshma
    "\u00b8": "\u0997\u09c1", "\u00bb": "\u0997\u09cd\u09a7",
    "\u00ba": "\u0997\u09cd\u09a6", "\u00b9": "\u099c\u09cd\u099e",
    "\u00bc": "\u0999\u09cd\u0995", "\u00bd": "\u0999\u09cd\u0997",
    "\u00be": "\u099c\u09cd\u099c", "\u00c0": "\u099c\u09cd\u099d",
    "\u00c1": "\u099c\u09cd\u099e", "\u00c2": "\u099e\u09cd\u099a",
    "\u00c3": "\u099e\u09cd\u099b", "\u00c4": "\u099e\u09cd\u099c",
    "\u00c5": "\u099e\u09cd\u099d", "\u00c6": "\u099f\u09cd\u099f",
    "\u00c7": "\u09a1\u09cd\u09a1", "\u00c8": "\u09a3\u09cd\u099f",
    "\u00c9": "\u09a3\u09cd\u09a0", "\u00ca": "\u09a3\u09cd\u09a1",
    "\u00cb": "\u09a4\u09cd\u09a4", "\u00cc": "\u09a4\u09cd\u09a5",
    "\u00ce": "\u09a4\u09cd\u09b0", "\u00cf": "\u09a6\u09cd\u09a6",
    "\u00d7": "\u09a6\u09cd\u09a7", "\u00d8": "\u09a6\u09cd\u09ac",
    "\u00d9": "\u09a6\u09cd\u09ae", "\u00da": "\u09a8\u09cd\u09a0",
    "\u00db": "\u09a8\u09cd\u09a1", "\u00dc": "\u09a8\u09cd\u09a7",
    "\u00dd": "\u09a8\u09cd\u09b8", "\u00de": "\u09aa\u09cd\u099f",
    "\u00df": "\u09aa\u09cd\u09a4", "\u00e0": "\u09aa\u09cd\u09aa",
    "\u00e1": "\u09aa\u09cd\u09b8", "\u00e2": "\u09ac\u09cd\u099c",
    "\u00e3": "\u09ac\u09cd\u09a6", "\u00e4": "\u09ac\u09cd\u09a7",
    "\u00e5": "\u09ad\u09cd\u09b0", "\u00e7": "\u09ae\u09cd\u09ab",
    "\u00e9": "\u09b2\u09cd\u0995", "\u00ea": "\u09b2\u09cd\u0997",
    "\u00eb": "\u09b2\u09cd\u099f", "\u00ec": "\u09b2\u09cd\u09a1",
    "\u00ed": "\u09b2\u09cd\u09aa", "\u00ee": "\u09b2\u09cd\u09ab",
    "\u00ef": "\u09b6\u09c1", "\u00f0": "\u09b6\u09cd\u099a",
    "\u00f2": "\u09b7\u09cd\u09a3", "\u00f3": "\u09b7\u09cd\u099f",
    "\u00f4": "\u09b7\u09cd\u09a0", "\u00f5": "\u09b7\u09cd\u09ab",
    "\u00f6": "\u09b8\u09cd\u0996", "\u00f7": "\u09b8\u09cd\u099f",
    "\u00f9": "\u09b8\u09cd\u09ab", "\u00fb": "\u09b9\u09c1",
    "\u00fc": "\u09b9\u09c3", "\u00fd": "\u09b9\u09cd\u09a8",
    "\u00fe": "\u09b9\u09cd\u09ae",
    "\u201c": "\u09c1",  # u-kar variant (ru)
    "\u201e": "\u09c3",  # ri-kar variant (srishti, prithibi)
    "\u00d0": "\u09a3\u09cd\u09a1",  # nda variant (brahmanda)
    "\u0192": "\u09c2",  # uu-kar variant (ruu)
    "\u201a": "\u09c2", "\u00e6": "\u09c1",
    "~": "\u09c2", "_": "\u09a5", "o": "\u09dc",
    "\u2021": "\u09c7", "\u2020": "\u09c7",   # e-kar slots
    "\u02c6": "\u09c8", "\u2030": "\u09c8",   # oi-kar slots
    "\u0160": "\u09d7",                          # ou-kar part
}
_CONJUNCTS = {**_HALF_FORMS, **_PHALA_GLYPHS, **_CONJUNCT_GLYPHS}

# Reph (র্) is typed after the cluster it sits on; keep a private marker
# until the reordering pass can move it in front.
_REPH = "\ue000"
_SPECIALS = {"©": _REPH}

# Multi-character variant spellings.  The scanner matches the
# longest table key first, so these win over their first character:
# অ + া typed as one independent আ, and the two-part vowel signs
# ো/ৌ typed with either e-kar slot (initial † or medial ‡).
_SEQUENCES = {
    "Av": "আ",
    "\u2020v": "ো", "\u2021v": "ো",   # †v / ‡v
    "\u2020\u0160": "ৌ", "\u2021\u0160": "ৌ",  # †Š / ‡Š
}

# The one ANSI -> Unicode table: every variant spelling above is
# merged into this single mapping, which the scanner consults with
# longest-match-first.  (Bullet • and ellipsis … are context
# sensitive and resolved in _scan.)
_TABLE: dict[str, str] = {}
for _part in (_INDEPENDENT_VOWELS, _CONSONANTS, _SIGNS, _DIGITS,
              _PUNCTUATION,
              _CONJUNCTS, _SPECIALS, _SEQUENCES):
    _TABLE.update(_part)

#: Public copy of the single ANSI -> Unicode mapping table.
ANSI_TO_UNICODE_TABLE = dict(_TABLE)
_MAX_KEY = max(len(key) for key in _TABLE)

# Context-sensitive slots, resolved during the scan:
#   •  ঙ্ only before a unit whose first consonant is ক খ গ ঘ ম
#      (শঙ্খ, আকাঙ্ক্ষা, সঙ্গ), else the ৈ-kar variant (অবৈধ, দৈর্ঘ্য).
#      In the real sample documents every bullet before a consonant
#      precedes খ/গ/ঘ/ক্ষ; no bullet-as-ৈ spelling occurs there, so
#      the ৈ reading is the fallback for non-velar following units.
#   …  ক্র after a half-form (তেজস্ক্রিয়), else ৃ (সংস্কৃতি)
_BULLET = "•"
_ELLIPSIS = "…"

_CONSONANT_SET = (set(_CONSONANTS.values())
                  | set(_CONJUNCT_GLYPHS.values())) - {
    # Sign-valued glyph slots are not consonant units, even
    # though they sit in the conjunct-glyph table (†/‡ = ে).
    "া", "ি", "ী", "ু", "ূ", "ৃ", "ে", "ৈ", "ো", "ৌ", "ৗ"}
_PRE_BASE = {"ি", "ে", "ৈ", "ো", "ৌ"}  # drawn before, stored after
_PHALA = set(_PHALA_GLYPHS.values())  # attach to the preceding cluster

# Independent-vowel merges produced by typing অ plus a dependent sign.
_VOWEL_MERGES = {
    "অা": "আ", "অি": "ই", "অী": "ঈ", "অু": "উ", "অূ": "ঊ",
    "অে": "এ", "অৈ": "ঐ", "অো": "ও", "অৌ": "ঔ",
}
# Two-part dependent vowels.  Written with escapes because the
# two-codepoint spellings render identically to the merged sign:
# U+09C7 U+09BE -> U+09CB (ো), U+09C7 U+09D7 -> U+09CC (ৌ).
# These are NOT identity mappings.
_SIGN_MERGES = {"\u09c7\u09be": "\u09cb", "\u09c7\u09d7": "\u09cc"}
_INDEPENDENT_VALUES = frozenset(_INDEPENDENT_VOWELS.values())
_REORDER_SIGNS = _PRE_BASE | {"া", "ী", "ু", "ূ", "ৃ"}
_VOWEL_SIGN_MERGES = {
    "া": "আ", "ি": "ই", "ী": "ঈ", "ু": "উ", "ূ": "ঊ",
    "ে": "এ", "ৈ": "ঐ", "ো": "ও", "ৌ": "ঔ",
}
_SIGN_AFTER_E = {"া": "ো", "ৗ": "ৌ"}
_REORDER_TRIGGER_VALUES = frozenset(_PRE_BASE | {_REPH})
_HASANTA_ENDINGS = frozenset(
    {value for value in _TABLE.values() if value.endswith("্")} | {"র্", "্"}
)
_MERGE_TRIGGER_VALUES = frozenset(
    {"ে", "অ", "ঁ", "র্", "্"}
    | {
        value
        for value in _TABLE.values()
        if value.startswith("্") or value.endswith("্")
    }
)
_SINGLE_TABLE = {key: value for key, value in _TABLE.items() if len(key) == 1}
_MULTI_TABLE = {key: value for key, value in _TABLE.items() if len(key) > 1}
_MULTI_MAX = max((len(key) for key in _MULTI_TABLE), default=1)
_MULTI_FIRST = frozenset(key[0] for key in _MULTI_TABLE)
_SCAN_SPECIAL = frozenset({_BULLET, _ELLIPSIS, "i"}) | _MULTI_FIRST
_FAST_SINGLE = {
    key: value for key, value in _SINGLE_TABLE.items() if key not in _SCAN_SPECIAL
}


def _scan(text: str) -> list[str]:
    """Map key codes to Unicode pieces, longest table key first,
    resolving the context-sensitive bullet/ellipsis slots."""
    pieces: list[str] = []
    append = pieces.append
    length = len(text)
    index = 0
    fast_get = _FAST_SINGLE.get
    single_get = _SINGLE_TABLE.get
    multi_get = _MULTI_TABLE.get
    table_get = _TABLE.get
    multi_first = _MULTI_FIRST
    multi_max = _MULTI_MAX
    special = _SCAN_SPECIAL
    while index < length:
        char = text[index]
        mapped = fast_get(char)
        if mapped is not None:
            append(mapped)
            index += 1
            continue
        if char in special:
            if char == _BULLET:
                following = text[index + 1] if index + 1 < length else ""
                next_piece = table_get(following, following)
                # Guard the empty string: "" in "কখগঘম" is True, so a
                # trailing bullet would wrongly read as ঙ্.  With no
                # following unit it takes the fallback ৈ reading
                # (the strict syllable parser rejects it as an orphan
                # pre-base sign; convert_text is lenient).
                first = next_piece[:1]
                append("ঙ্" if first and first in "কখগঘম" else "ৈ")
                index += 1
                continue
            if char == _ELLIPSIS:
                append("ক্র" if pieces and pieces[-1].endswith("্") else "ৃ")
                index += 1
                continue
            if char == "i" and index + 1 < length and text[index + 1] == "\u00a8":
                # র letter + য-ফলা is র‍্য (র + ZWJ + ্য), as in র‍্যাব;
                # reph + য-ফলা (©¨, ধৈর্য্য) is plain র্য and unaffected.
                append("র\u200d")
                index += 1
                continue
            if char in multi_first and index + 1 < length:
                if multi_max == 2:
                    mapped = multi_get(text[index:index + 2])
                    if mapped is not None:
                        append(mapped)
                        index += 2
                        continue
                else:
                    mapped = None
                    for width in range(min(multi_max, length - index), 1, -1):
                        mapped = multi_get(text[index:index + width])
                        if mapped is not None:
                            append(mapped)
                            index += width
                            break
                    if mapped is not None:
                        continue
            mapped = single_get(char)
            append(mapped if mapped is not None else char)
        else:
            append(char)
        index += 1
    return pieces


def _cluster_end(pieces: list[str], start: int, pre: str = "") -> int:
    """Index just past the consonant cluster beginning at ``start``.

    A cluster is a first glyph unit plus continuations: phala
    glyphs, explicit hasanta joining the next unit, and the reph
    marker.  A half-form only joins a following unit when it is
    itself joined (cluster-initial, or after hasanta); a half-form
    after a complete unit opens the next syllable, so a pre-base
    sign never swallows it across the junction.
    """
    end = start
    need_unit = False
    first = True
    while end < len(pieces):
        piece = pieces[end]
        if piece == _REPH:
            # Reph is typed after the letter/cluster it sits on
            # (সর্বত্র me©Î, কর্মস্থল Kg©¯’j, পর্যন্ত ch©šÍ): it
            # closes this cluster even when ত্র/ক্ষ/a half-form
            # follows.  There is no next-syllable exception.
            end += 1
            continue
        if need_unit:
            # A dead half-form/hasanta at a syllable end must not
            # swallow the next segment (w¤7 = ম্ি|৭, wšA = ন্ি|অ):
            # only a consonant unit/phala can be the joined unit.
            if not (piece in _CONSONANT_SET or piece in _PHALA
                    or piece in ("ক্র", "দ্ব")
                    or (piece.endswith("্") and len(piece) > 1)):
                break
            end += 1
            need_unit = piece.endswith("্") and len(piece) > 1
            if pieces[start] == "ঙ্" and end - start >= 2:
                # Bullet-ঙ্ joins exactly one unit, even a
                # half-form (••¤K = ঙ্ম্ৈ|ক, not ঙ্ম্কৈ).
                need_unit = False
            first = False
            continue
        if first:
            end += 1
            need_unit = piece.endswith("্") and len(piece) > 1
            first = False
            continue
        if piece == "্":
            end += 1
            need_unit = True
            continue
        if pre == "ে" and piece in ("া", "ৗ"):
            # Two-part ো/ৌ: the া/ৗ belongs to this syllable, and a
            # reph typed after it (সর্বোচ্চ m‡ev©”P) closes it too.
            end += 1
            continue
        if piece in _PHALA and piece.startswith("্"):
            end += 1
            continue
        break
    return end


def _reorder(pieces: list[str]) -> list[str]:
    """Move pre-base vowel signs and reph into logical Unicode order."""
    if _REORDER_TRIGGER_VALUES.isdisjoint(pieces):
        return pieces
    index = 0
    length = len(pieces)
    pre_base = _PRE_BASE
    consonants = _CONSONANT_SET
    phala = _PHALA
    reph = _REPH
    while index < length:
        piece = pieces[index]
        if piece in pre_base and index + 1 < length:
            next_piece = pieces[index + 1]
            if (next_piece in consonants or next_piece.endswith("্")
                    or next_piece in ("ক্র", "দ্ব", reph)):
                end = _cluster_end(pieces, index + 1, pre=piece)
                cluster = pieces[index + 1:end]
                reph_present = reph in cluster
                if reph_present:
                    cluster = [p for p in cluster if p != reph]
                sign = piece
                if piece == "ে" and cluster and cluster[-1] in ("া", "ৗ"):
                    sign = "ো" if cluster[-1] == "া" else "ৌ"
                    cluster = cluster[:-1]
                if reph_present:
                    replacement = ["র্", *cluster, sign]
                else:
                    replacement = [*cluster, sign]
                pieces[index:end] = replacement
                index += len(replacement)
                length = len(pieces)
                continue
        elif piece == reph:
            # Reph belongs in front of the cluster already emitted,
            # after any vowel sign that cluster carries: it is typed
            # after that cluster (সর্বত্র me©Î), after its post sign
            # (ভর্তা fZv©, ধর্মীয় agx©q, সর্বোচ্চ m‡ev©”P), or before
            # a phala continuation of it (ধৈর্য্য ˆah©¨).
            if index == 0 or pieces[index - 1] in _INDEPENDENT_VALUES \
                    or pieces[index - 1] in ("আ", " ", "\t", "\n"):
                # No preceding cluster (unattested in samples):
                # lenient prefix reading, র্ before what follows.
                pieces[index] = "র্"
                index += 1
                continue
            sign = ""
            pos = index
            if pieces[pos - 1] in _REORDER_SIGNS:
                sign = pieces[pos - 1]
                del pieces[pos - 1]
                pos -= 1
                length -= 1
            # Walk back over the final cluster: phala signs, then a
            # consonant, then any half-form + consonant pairs before it.
            start = pos
            while start > 0 and pieces[start - 1] in phala \
                    and pieces[start - 1].startswith("্"):
                start -= 1
            if start > 0:
                start -= 1
            # Only an explicit hasanta piece joins the preceding
            # consonant into this cluster (K&K© = র্ক্ক).  A
            # half-form piece (ন্) before the final consonant may
            # belong to the previous syllable (AšK© = অ|ন্র্ক,
            # not র্অন্ক), so the walk-back must not cross it.
            while start >= 2 and pieces[start - 1] == "্":
                start -= 2
            cluster = pieces[start:pos]
            after = pos + 1
            while after < length and pieces[after] in phala \
                    and pieces[after].startswith("্"):
                after += 1
            trailing = pieces[pos + 1:after]
            replacement = ["র্", *cluster, *trailing]
            if sign:
                replacement.append(sign)
            pieces[start:after] = replacement
            index = start + len(replacement)
            length = len(pieces)
            continue
        index += 1
    return pieces


def _merge_pieces(pieces: list[str]) -> list[str]:
    """Apply sign/vowel merges between adjacent pieces only.

    Scoped to neighbouring pieces from the scan/reorder pass --
    never a global str.replace over the joined string -- so a
    merge cannot fire across a syllable boundary where the two
    halves belong to different syllables (e.g. independent অ
    ending one syllable and a pre-base sign opening the next:
    A†K = অকে, AwK = অকি; the sign is reordered onto its own
    cluster before this pass and is no longer adjacent to অ).
    Also fixes, piece-locally: chandrabindu typed before
    য-ফলা/া belongs after them (প্যাঁচ, হ্যাঁ), and a half-form
    piece ending in hasanta followed by a phala piece starting
    with hasanta would emit the hasanta twice.
    """
    if _MERGE_TRIGGER_VALUES.isdisjoint(pieces):
        return pieces
    out: list[str] = []
    append = out.append
    after_e = _SIGN_AFTER_E
    vowel_merges = _VOWEL_SIGN_MERGES
    hasanta_endings = _HASANTA_ENDINGS
    prev = ""
    prev_hasanta = False
    for piece in pieces:
        if prev:
            if prev_hasanta and piece.startswith("্"):
                piece = piece[1:]
                if not piece:
                    continue
            if prev == "ে":
                merged = after_e.get(piece)
                if merged is not None:
                    out[-1] = merged
                    prev = merged
                    prev_hasanta = False
                    continue
            elif prev == "অ":
                merged = vowel_merges.get(piece)
                if merged is not None:
                    out[-1] = merged
                    prev = merged
                    prev_hasanta = False
                    continue
        append(piece)
        prev = piece
        prev_hasanta = piece in hasanta_endings
    if "ঁ" not in out:
        return out
    # ে + ঁ + া/ৗ is োঁ/ৌঁ (‡KuŠ = কৌঁ).
    index = 0
    while index + 2 < len(out):
        if out[index] == "ে" and out[index + 1] == "ঁ" \
                and out[index + 2] in ("া", "ৗ"):
            merged = "ো" if out[index + 2] == "া" else "ৌ"
            out[index:index + 3] = [merged, "ঁ"]
        index += 1
    # Chandrabindu before া belongs after it (Kuv = কাঁ).
    index = 0
    while index + 1 < len(out):
        if out[index] == "ঁ" and out[index + 1] == "া":
            out[index:index + 2] = ["া", "ঁ"]
        index += 1
    # Chandrabindu: [ঁ][্য ...][া] -> [্য ...][া][ঁ], within the
    # piece sequence of one syllable (phala attaches backwards).
    index = 0
    while index < len(out):
        if out[index] == "ঁ":
            end = index + 1
            while end < len(out) and out[end] == "্য":
                end += 1
            if end > index + 1 and end < len(out) and out[end] == "া":
                out[index:end + 1] = out[index + 1:end + 1] + ["ঁ"]
        index += 1
    return out


import contextvars as _contextvars
from contextlib import contextmanager as _contextmanager

_keep_latin_ctx = _contextvars.ContextVar("ansi2unicode_keep_latin", default=())


@_contextmanager
def keep_latin_words(words):
    """Context: convert_text keeps these Latin words as typed inside it."""
    token = _keep_latin_ctx.set(tuple(words or ()))
    try:
        yield
    finally:
        _keep_latin_ctx.reset(token)


def convert_text(text: str, *, keep_latin=()) -> str:
    """Convert a Classic ANSI string to Unicode Bengali.

    ``keep_latin`` lists English words typed in the Classic ANSI font that
    must stay as typed instead of being read as Bengali key codes.
    English spans marked ``⟦...⟧`` are likewise kept as typed, with
    the markers removed; only the Classic ANSI parts are converted.

    Output is NFC, which fixes one standard form everywhere:
    ড় = ড + ়, ঢ় = ঢ + ়, য় = য + ় (the precomposed code
    points are composition exclusions), and ৎ stays its own
    letter (U+09CE), never ত + hasanta.
    """
    if not text:
        return ""
    marked: dict[str, str] = {}
    if "⟦" in text or "⟧" in text:
        from ._markers import protect_marked

        text, marked, _problems = protect_marked(text)
    protected: dict[str, str] = {}
    context_words = _keep_latin_ctx.get()
    if keep_latin or context_words:
        words = set(keep_latin)
        words.update(context_words)
        for number, word in enumerate(
            sorted((word for word in words if word), key=len, reverse=True)
        ):
            if word in text:
                token = "\ue100" + chr(0xE200 + number) + "\ue101"
                protected[token] = word
                text = text.replace(word, token)
    pieces = _merge_pieces(_reorder(_scan(text)))
    result = "".join(pieces)
    del pieces
    if protected:
        for token, word in protected.items():
            result = result.replace(token, word)
    if marked:
        from ._markers import restore_marked

        result = restore_marked(result, marked)
    if not result.isascii():
        result = unicodedata.normalize("NFC", result)
    return result
