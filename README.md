# ansi2unicode

<p>
  <img alt="Version 1.0" src="https://img.shields.io/badge/version-1.0-6C5CE7?style=for-the-badge">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="License AGPL-3.0-or-later" src="https://img.shields.io/badge/license-AGPL--3.0--or--later-00A86B?style=for-the-badge">
</p>

Convert Bangla Classic ANSI text and documents to Unicode. The library is forward only and works without a browser.

## Install

```sh
pip install .
```

For PDF and DOCX conversion, install PyMuPDF too:

```sh
pip install ".[documents]"
```

## Convert text

```python
from ansi2unicode import convert_text

print(convert_text("wbwØ©avq evsjv"))
# নির্দ্বিধায় বাংলা

# Keep English words as typed:
print(convert_text("DNA wbwØ©avq", keep_latin=["DNA"]))
# DNA নির্দ্বিধায়
```

## Convert files

```python
from ansi2unicode import convert_file

paths = convert_file(
    "book.pdf",
    "out/",
    formats=("pdf", "docx", "epub", "md", "html"),
)
print(paths)
```

Supported inputs are ANSI PDF and DOCX. Output can be PDF, DOCX, EPUB, Markdown or printable HTML.

## Command line

```sh
echo 'wbwØ©avq' | ansi2unicode
ansi2unicode book.pdf -f pdf docx epub md html -o out/
python -m ansi2unicode notes.txt
```

Run `ansi2unicode --help` for all options. Use `--font-dir DIR` or `ANSI2UNICODE_FONT_DIR` to override the bundled fonts.

## More

- Bundled Noto Serif Bengali W94 fonts are under the SIL Open Font License 1.1.
- Grammar notes are in [GRAMMAR.md](GRAMMAR.md).
- Version starts at 1.0 and advances by one step per code change: `1.0 -> 1.1 ... -> 1.9 -> 2.0`. Run `python scripts/bump_version.py` before committing a code change.
- Docs-only changes do not trigger GitHub CI.

License: AGPL-3.0-or-later. Copyright (C) 2026 Arnab Das.
