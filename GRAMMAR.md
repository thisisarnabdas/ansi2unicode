# Grammar of valid ANSI Bangla text (conditional argument)

Forward direction only: ANSI (Classic) → Unicode.
The Unicode → ANSI reverse direction is not supported.

This document defines which ANSI texts are *valid* under this
grammar, how they split into syllables, and why — conditional on
the grammar and table matching real Classic ANSI spelling —
converting syllable by syllable distributes over a text.  It is
NOT a proof that the grammar/table are correct: the exhaustive
enumeration's expected values are constructed by the same
spelling rules the converter implements, so it largely tests
self-consistency.  Correctness evidence against reality is the
hand-checked real-word oracle (`the hand-checked real-word tests`,
common dictionary words whose ANSI spellings occur in real
sample documents) and the sample-document benchmark.  Earlier
versions of this document claimed more than that, and its reph
and bullet rules misread common words (সর্বত্র, সর্বস্ব, অবৈধ,
র‍্যাব); those rules are corrected below and every such bug is
in the oracle test set.  The executable form is
`ansi2unicode/_syllables.py`; `ansi2unicode/_syllables.py`
the exhaustive_check helper runs the exhaustive check.

## 1. Tokens

Input is a string of Classic ANSI key codes (Latin-1 range) plus
atoms. Tokenization is longest-match against the single
ANSI → Unicode table (`ANSI_TO_UNICODE_TABLE`, 185 keys). The
only multi-character keys are `Av` (আ), `†v`/`‡v` (ো) and
`†Š`/`‡Š` (ৌ); in each case the second character is a
continuation of the first (post sign after a vowel or pre-base
sign), so tokenizing them as one key or two never changes the
segmentation or the output.

Every code belongs to exactly one class, by its Unicode value:

| class | meaning | examples |
|---|---|---|
| independent | independent vowel | `A` অ … `J` ঔ, `Av` আ |
| unit | consonant or precomposed conjunct glyph | `K` ক, `ÿ` ক্ষ, `Î` ত্র |
| half | half-form glyph, value ends in hasanta | `š` ন্, `¯` স্ |
| phala | subjoined glyph, value starts with hasanta | `¨` ্য, `ª` র্‌র-phala, `‘` ্তু |
| fused | consonant + sign in one glyph | `¸` গু, `ï` শু, `û` হু, `ü` হৃ |
| hasanta | explicit hasanta | `&` |
| reph | reph marker, typed inside its cluster | `©` |
| pre | pre-base vowel sign, typed before the cluster | `w` ি, `†`/`‡` ে, `ˆ`/`‰` ৈ |
| pre_two | two-part sign typed before the cluster | `†v` ো, `†Š` ৌ |
| post | post-base vowel sign | `v` া, `x` ী, `y` ু, `z` ূ, `Š` ৗ, variants `æ` `ƒ` |
| nasal | ং ঃ ঁ | `s` `t` `u` |
| digit / danda | | `0`–`9`, `\|` ।, `\` ॥ |
| atom | space, punctuation not in the table | |
| context | bullet `•`, ellipsis `…` | see §3 |

The 36 consonant units, in layout order, are
ক খ গ ঘ ঙ চ ছ জ ঝ ঞ ট ঠ ড ঢ ণ ত থ দ ধ ন প ফ ব ভ ম য র ল শ ষ স হ
ড় ঢ় য় ৎ (codes `K`–`r` in layout order). ড়/ঢ়/য় are single
units; ৎ is its own letter, never ত + hasanta.

## 2. Productions (EBNF)

```ebnf
text        := segment*
segment     := syllable | independent | digit | danda | atom

syllable    := pre? cluster post? reph_after_sign? nasal*
pre         := "w" | "†" | "‡" | "ˆ" | "‰" | "•"   (* bullet as ৈ, §3 *)
             | "†v" | "‡v" | "†Š" | "‡Š"
cluster     := first_unit continuation*
first_unit  := unit | fused | half joined_unit | bullet_ng joined_unit
joined_unit := unit | half joined_unit | phala | "…"   (* … = ক্র *)
continuation:= phala
             | "&" joined_unit?          (* explicit hasanta *)
             | "©"                       (* reph, typed after its cluster *)
             | "u" phala                 (* ঁ before য-ফলা *)
post        := "v" | "x" | "y" | "z" | "æ" | "ƒ" | "‚" | "“"
             | "~" | "Š" | "…"           (* … = ৃ here *)
nasal       := "s" | "t" | "u"           (* each at most once *)

independent := ("A".."J" | "Av") (continuation+ post?)? nasal*
             | ("A".."J" | "Av") post? nasal*
             (* NO pre after an independent vowel: Avwg is আ|মি,
                never আ+ি|ম; a pre sign opens the next syllable *)
bullet_ng   := "•"              (* ঙ্, §3 *)
```

Constraints the EBNF does not show, all enforced by the parser:

- At most one vowel sign per syllable. A `pre` sign forbids a
  `post` sign, except ে (`†`/`‡`) + া (`v`) = ো and
  ে + ৗ (`Š`) = ৌ. A `fused` glyph already carries its sign:
  no `pre` before it, no `post` after it. The phala glyph
  `‘` (্তু) likewise carries its sign.
- A cluster may end dead: a trailing `half` or `&` with no
  joined unit (ন্, ক্).
- Reph `©` occurs at most once per syllable and is typed
  AFTER the letter/cluster it sits on: after the cluster
  (কর্ম `Kg©`, সর্বত্র `me©Î`, কর্মস্থল `Kg©¯’j`, পর্যন্ত
  `ch©šÍ`), after its vowel sign (ভর্তা `fZv©`, ধর্মীয়
  `agx©q`, সর্বোচ্চ `m‡ev©”P`), before a phala continuation
  (ধৈর্য্য `ˆah©¨`), or after the first consonant of an explicit
  hasanta cluster (র্ক্খ `K©&L`).  There is no exception when
  ত্র/ক্ষ/a half-form follows, and no reph prefix: কর্ক্ষ is
  spelled `Kÿ©`, কির্ত্র `wKÎ©`.  Sample evidence: `©Î` occurs
  only in সর্বত্র (37x), `©ÿ` in সর্বক্ষণ/কর্মক্ষম/দীর্ঘক্ষণ,
  `©¯` in কর্মস্থল, `©š` in পর্যন্ত — in every case the reph
  belongs to the preceding letter.
- `u` (ঁ) may also appear inside the cluster before a phala
  glyph (প্যাঁচ `cu¨vP`); it is then the syllable's chandrabindu
  and does not repeat in `nasal*`.

Conversion of a syllable: move the pre-base sign after the
cluster, move reph (র্) before the cluster, join ে+া → ো and
ে+ৗ → ৌ, place ঁ after য-ফলা/া, collapse a doubled hasanta
(half-form + phala glyph), and normalize to NFC
(ড় = ড+়, ঢ় = ঢ+়, য় = য+়; ৎ stays U+09CE).

## 3. The two context slots

- Bullet `•` is ঙ্ only before a unit whose first consonant
  is ক, খ, গ, ঘ or ম (শঙ্খ `k•L`, আকাঙ্ক্ষা `AvKv•ÿv`,
  সঙ্গ `m•M`, বাঙ্ময় `ev•gq`, ক্ঙ্খ `K&•L`); otherwise it is
  the ৈ-kar variant (অবৈধ `A•ea`).  The reading depends only
  on the FOLLOWING unit, never on the left neighbour, so a
  bullet syllable converts independently.  Evidence: in the
  real sample documents (43 bullets) every bullet before a
  consonant precedes খ (23), গ (8), ঘ (4) or ক্ষ (6); no
  bullet-as-ৈ spelling occurs there (ৈ is spelled `ˆ`/`‰`),
  so the ৈ reading is a fallback for non-velar following
  units, attested by অবৈধ-type spellings.  In the bundled
  W94 Unicode font the bullet slot is a literal bullet glyph,
  not ৈ; no Classic ANSI font was available to inspect.
- Ellipsis `…` is ক্র when it is a joined unit after a
  half-form (স্ক্র `¯…`), and ৃ as a post sign after a complete
  cluster (কৃ `K…`). The parser state decides; there is no
  free choice.

## 4. The finite syllable inventory

A *canonical syllable* is a tuple
(reph?, cluster, sign, nasal) where

- cluster is 1–3 consonants; for length 2–3 the first consonant
  is not র (র্ + cluster is the reph dimension, counted
  separately, so র-initial clusters are not double-counted);
- sign is one of the 11 dependent vowel signs or inherent;
- nasal is one of ং ঃ ঁ or none.

Count: clusters = 36 + 35·36 + 35·36·36 = 46,656;
syllables = 46,656 × 2 (reph) × 11 (sign) × 4 (nasal)
= **4,105,728**. The list is finite because every production
above is bounded: the inventory bounds cluster length at 3.
The parser itself accepts longer clusters by the same
continuation rules; §6 covers those by induction on
continuations. No phonotactic claim is made: the inventory
includes every consonant combination, possible or not, so
coverage does not depend on which conjuncts Bengali allows.

Each canonical syllable is spelled in ANSI by the explicit
spelling rules: consonant codes joined by `&`, reph `©` after
the first consonant code, pre-base sign code before the
cluster, post sign code after it, nasal code last
(e.g. র্ক্খি = `wK©&L`). Expected Unicode is constructed from
the tuple. Variant glyph spellings — precomposed conjuncts,
half-forms, phala glyphs, fused glyphs, variant sign codes,
the context slots in each reading — are enumerated separately
(252 forms) with expected Unicode built from the table value
plus its minimal context.

Exhaustive result (forward only): every canonical syllable and
every variant form converts, via both `convert_text` and the
syllable parser, to exactly the constructed Unicode, as exactly
one segment. See `CONVERTER_PROOF_REPORT.md` for the run counts.

## 5. Unique segmentation

Claim: valid text has exactly one segmentation into segments.

The parser is deterministic: tokenization is longest-match
(§1, where the only ambiguity is inert), and at each segment
the productions plus these junction rules force every boundary:

1. No boundary after a joiner: `pre`, `half`, `&`, or a
   reph that opens the next syllable (rule 3). A pre-base sign
   binds to the cluster after it; a half-form or explicit
   hasanta binds to the unit after it (or ends the syllable
   dead, if no unit follows — decided by the next token).
2. No boundary before a continuation: `phala`, `post`,
   `nasal`, or `u` before a phala glyph. These cannot open a
   syllable, so they belong to the syllable on their left.
3. Reph `©` always belongs to the syllable on its left — it
   is typed after the cluster/sign it sits on — even when
   ত্র/ক্ষ/a half-form follows (সর্বত্র `me©Î` = স | র্ব | ত্র;
   কর্মস্থল `Kg©¯’j` = ক | র্ম | স্থ | ল; পর্যন্ত `ch©šÍ`).
   A boundary therefore falls AFTER `©`, never before it
   (except after an atom/independent vowel, where no cluster
   precedes).  Inside a pre-base syllable the sign's cluster
   includes a trailing reph and a ে+া/ৗ second part, then
   stops (সর্বোচ্চ `m‡ev©”P` = স | র্বো | চ্চ).
4. A half-form after a complete unit opens a new syllable
   (it is not a continuation); a half-form that is itself
   joined (cluster-initial, or after `&`) binds to its unit.
   Hence `K&K` is one syllable ক্ক (rule 1: no boundary after
   `&`), never ক্ | ক; and `KK` is ক | ক.
5. Bullet reading is forced by the following unit alone
   (§3); ellipsis by parser state.  Neither needs left
   context, so syllable independence is not broken by §3 —
   an earlier left-context bullet rule did break it and was
   wrong.
6. Independent vowels, digits, danda and atoms open segments;
   a following `post`/`nasal`/phala continuation binds to an
   independent vowel (অ্যা `A¨v`, অং `As`).  A `pre` sign
   never binds to an independent vowel — it opens the next
   syllable (আমি `Avwg` = আ | মি) — and anything else starts
   a new segment.

Since every inter-token position is either forced-boundary or
forced-no-boundary by the token classes and rules 1–6, and the
parser consumes exactly the maximal syllable those rules
delimit, any grammar-valid segmentation must agree with the
parser at the first boundary, hence by induction on position
at every boundary. ∎

This is also tested mechanically: `count_parses` brute-forces
every segmentation into substrings that each parse as one
segment and whose boundaries satisfy rules 1–6, and the suite
asserts the count is 1 on bounded random valid texts.

## 6. Conditional induction (not a correctness proof)

Conditional statement. For every text T valid under the
grammar of §2, `convert_text_syllabic(T) = convert_text(T)`,
and both equal the concatenation of the per-syllable values
AS DEFINED BY THE TABLE AND RULES.  Whether those values are
the correct Unicode for real Classic ANSI text is a separate,
empirical question (§7); this section does not settle it.

Proof sketch. By §5, T has a unique segmentation
T = S₁…Sₙ into syllables and atoms. Atoms convert to
themselves (digits and danda by the table). For syllables,
the exhaustive check (§4) covers the base cases: every
canonical syllable (cluster ≤ 3, every sign/nasal/reph) and
every variant glyph spelling converts to its constructed
value in isolation.  Constructed expected values come from
the same spelling rules, most canonical syllables use explicit
`&` chains, and real conjunct glyphs are enumerated mostly in
isolation — so this is a self-consistency check, not an
independent oracle.  The independent check is
`the hand-checked real-word tests`: hand-checked dictionary words,
conjuncts in-word, every bug found included.
A syllable whose cluster is longer than 3 is a canonical
syllable plus extra continuations (phala, `&` + unit, reph);
each continuation appends a fixed Unicode piece
(্ + consonant, or র্ at the front) independently of the rest,
so correctness extends by induction on the number of
continuations — the same step the parser and the converter's
cluster walk both implement. Junction independence: by rules
1–6 no conversion rule crosses a segment boundary — pre-base
reordering, reph movement, ে+া/ে+ৗ joining, chandrabindu
placement and hasanta collapsing are all intra-syllable, and
the bullet reading (§3) is decided by the following unit
inside its own syllable, so no rule crosses a boundary.
Therefore conversion distributes over the segmentation:
convert(T) = convert(S₁)…convert(Sₙ), and induction on n
gives the result for any length. ∎

## 7. Assumptions and limits

- Valid text only. Invalid text (unknown codes, orphan or
  repeated vowel signs, stray reph) is outside the theorem:
  `convert_text` passes unknown codes through and diagnostics
  flag them; `parse_ansi_syllables` raises `SyllableError`.
- English mixing is outside the grammar. `keep_latin` words,
  ⟦…⟧ markers and font-name separation are handled by other
  layers before/around conversion; inside those spans the
  theorem does not apply because the text is not ANSI.
- Variant spellings are many-to-one (¶ and ÿ both ক্ষ; † and ‡
  both ে). The theorem is about the Unicode result, not about
  recovering the original spelling.
- Bullet-as-ৈ is unattested in the sample documents (§3);
  if a real corpus uses `•` differently before non-velars,
  that reading will be wrong there.  র letter + য-ফলা
  (`i¨`) outputs র + ZWJ + ্য (র‍্যাব); reph + য-ফলা (`©¨`)
  outputs plain র্য.
- Exhaustive enumeration bounds cluster length at 3 (§4);
  longer clusters rest on the continuation induction in §6,
  tested by random valid texts, not by enumeration.
- Documents (PDF/DOCX/EPUB/Markdown/HTML) are outside the
  theorem: it covers the text conversion those pipelines call,
  not layout extraction or rendering.
