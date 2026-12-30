# ansi2unicode

Version 1.0. Convert Bangla Classic ANSI text and documents to Unicode.

Forward only: Classic ANSI to Unicode. Reverse Unicode to ANSI conversion is not supported.

License: AGPL-3.0-or-later. Copyright (C) 2026 Arnab Das.
Bundled Noto Serif Bengali W94 fonts are under the SIL Open Font License 1.1 (see `ansi2unicode/fonts/OFL.txt`).

## Install

```sh
pip install .
```

PDF and DOCX document conversion needs PyMuPDF:

```sh
pip install ".[documents]"
```

## Text

```python
from ansi2unicode import convert_text

convert_text("wbwØ©avq evsjv")     # ANSI -> Unicode: নির্দ্বিধায় বাংলা
```

`convert_text(text, keep_latin=[...])` keeps listed English words as typed during conversion.

## Syllable grammar

`GRAMMAR.md` defines valid ANSI text formally: token classes, EBNF productions for a syllable, junction rules and segmentation. The induction in `GRAMMAR.md` is conditional on the grammar and table matching real Classic ANSI spelling. Correctness is checked by the conversion tests, not claimed as a formal proof.

```python
from ansi2unicode import convert_text, parse_ansi_syllables, convert_text_syllabic

[s.unicode for s in parse_ansi_syllables("wbwØ©avq")]
# ['নি', 'র্দ্বি', 'ধা', 'য়']
convert_text_syllabic("wbwØ©avq") == convert_text("wbwØ©avq")
```

The executable grammar is in `ansi2unicode/_syllables.py`; `exhaustive_check` runs the exhaustive syllable check.

## Documents

PDF or DOCX input; PDF, DOCX, EPUB, Markdown or printable HTML output. Layout is measured from the source; tables, pictures, headers, footers and footnotes are preserved; W94 fonts are embedded.

```python
from ansi2unicode import convert_file, convert_pdf, convert_docx

convert_file("book.pdf", "out/", formats=("pdf", "docx", "epub", "md", "html"))
```

Font override: `font_dir=` / `ANSI2UNICODE_FONT_DIR` / `--font-dir`.

## CLI

```sh
echo 'wbwØ©avq' | ansi2unicode
ansi2unicode book.pdf -f pdf docx epub md html -o out/
python -m ansi2unicode notes.txt
```

## Design checklist

One layout: Classic ANSI. Real sample documents were used as the conversion benchmark; sample files themselves are not redistributed with this package.

- **Safe input.** Word/PDF font names decide what is Classic ANSI text.
  Legacy text files are read with encoding detection (BOM, UTF-16, UTF-8, Windows-1252, Latin-1 fallback) so no character is lost: `decode_legacy_bytes`, `read_legacy_text`.
- **English separation.** By font name in documents, `keep_latin=[...]` words, or `⟦...⟧` markers in plain text (kept as typed, markers removed). Only the Classic ANSI parts are converted.
- **One table.** `ANSI_TO_UNICODE_TABLE` is the single ANSI to Unicode mapping, including variant spellings and multi-character sequences; the scanner matches longest first. Bullet and ellipsis slots are context-sensitive (see `GRAMMAR.md`).
- **Reordering.** ि/ে/ৈ and two-part ো/ৌ move after the consonant cluster, ে+া joins to ো, ে+ৗ joins to ৌ, and reph (র্) moves before the cluster. Reph `©` is typed after the letter/cluster/sign it sits on (সর্বত্র `me©Î`, ভর্তা `fZv©`), with no exception before ত্র/ক্ষ/half-forms. Bullet `•` is ঙ্ only before ক/খ/গ/ঘ/ম-initial units, else ৈ (অবৈধ `A•ea`). র letter with য-ফলা is র‍্য with ZWJ (র‍্যাব `i¨ve`).
- **Standard forms.** Output is NFC: ড় = ড+়, ঢ় = ঢ+়, য় = য+় everywhere; ৎ is its own letter (U+09CE, code `r`), never ত+hasanta.
- **Diagnostics.** Unknown codes pass through unchanged but are flagged, never silently guessed:

  ```python
  from ansi2unicode import convert_text_with_diagnostics
  text, problems = convert_text_with_diagnostics("Kvv")
  # problems: [Diagnostic(kind='repeated_vowel_sign', ...)]
  ```

  Kinds: `unknown_code`, `repeated_vowel_sign`, `orphan_vowel_sign`, `unclosed_marker`, `stray_marker`. CLI: `--diagnostics`, `--strict`.
- **Tests.** `tests/test_ansi2unicode.py` covers conversion cases, keep English words, tracked DOCX insertions, PDF layout output and PDF/DOCX/Markdown file conversion.

## Versioning

Version starts at 1.0. Each code change increments the version by one step:
1.0 -> 1.1 -> 1.2 -> ... -> 1.9 -> 2.0 -> 2.1 -> ... -> 2.9 -> 3.0.

Documentation-only changes do not bump the version and do not trigger GitHub CI.
Use `python scripts/bump_version.py` from the repository root to advance the version before committing a code change.
