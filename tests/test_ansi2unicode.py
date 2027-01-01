# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ansi2unicode text and document conversion."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import ansi2unicode
from ansi2unicode import (
    convert_file,
    convert_text,
    convert_text_syllabic,
    convert_text_with_diagnostics,
    parse_ansi_syllables,
)
from ansi2unicode.api import FONT_DIR


def make_docx_body(path: Path, body_xml: str) -> None:
    document = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body>{body_xml}</w:body>
</w:document>'''
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
        )
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        )


def make_sample_docx(path: Path, text: str = "DNA wbwØ©avq") -> None:
    make_docx_body(
        path,
        '<w:p><w:r><w:rPr><w:rFonts w:ascii="SutonnyMJ" w:hAnsi="SutonnyMJ" '
        'w:cs="SutonnyMJ"/><w:sz w:val="24"/></w:rPr>'
        f"<w:t>{text}</w:t></w:r></w:p>",
    )


class Ansi2UnicodeTests(unittest.TestCase):
    def test_public_api_version_and_fonts(self):
        self.assertRegex(ansi2unicode.__version__, r"^\d+\.[0-9]$")
        font_dir = Path(FONT_DIR)
        for name in (
            "NotoSerifBengaliW94-Regular.ttf",
            "NotoSerifBengaliW94-Bold.ttf",
            "NotoSerifBengaliW94Digits-Regular.ttf",
            "NotoSerifBengaliW94Digits-Bold.ttf",
            "OFL.txt",
        ):
            self.assertTrue((font_dir / name).is_file(), name)

    def test_convert_text_glyph_and_reordering_cases(self):
        cases = [
            ("wbwØ©avq", "নির্দ্বিধায়"),
            ("evsjv", "বাংলা"),
            ("cu¨vP", "প্যাঁচ"),
            ("nu¨v", "হ্যাঁ"),
            ("Pvu`", "চাঁদ"),
            ("bv \\", "না ॥"),
            ("AvKv•ÿv", "আকাঙ্ক্ষা"),
            ("k•L", "শঙ্খ"),
            ("•`‡N©¨i", "দৈর্ঘ্যের"),
            ("ˆL", "খৈ"),
            ("†ZRw¯…q", "তেজস্ক্রিয়"),
            ("ms¯‥…wZ", "সংস্কৃতি"),
            ("Kwú", "কপি"),
            ("m¤úwK©", "সম্পর্কি"),
            ("Zxÿè", "তীক্ষ্ণ"),
            ("cÖkœ", "প্রশ্ন"),
            ("Drme", "উৎসব"),
            ("nVvr", "হঠাৎ"),
            ("123", "১২৩"),
            ("Avwg evsjvq Mvb MvB, evsjv Avgvi fvlv", "আমি বাংলায় গান গাই, বাংলা আমার ভাষা"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(convert_text(raw), expected)
        self.assertEqual(convert_text(""), "")

    def test_keep_english_words(self):
        self.assertEqual(convert_text("DNA wbwØ©avq", keep_latin=["DNA"]), "DNA নির্দ্বিধায়")
        self.assertNotEqual(convert_text("DNA wbwØ©avq"), "DNA নির্দ্বিধায়")
        self.assertEqual(convert_text("⟦DNA⟧ wbwØ©avq"), "DNA নির্দ্বিধায়")

    def test_diagnostics_and_syllables(self):
        self.assertEqual(parse_ansi_syllables("wbwØ©avq")[0].unicode, "নি")
        self.assertEqual(
            convert_text_syllabic("wbwØ©avq"), convert_text("wbwØ©avq")
        )
        text, problems = convert_text_with_diagnostics("Kvv")
        self.assertTrue(text)
        self.assertTrue(any(problem.kind == "repeated_vowel_sign" for problem in problems))

    def test_file_conversion_keeps_tracked_insertions(self):
        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "tracked.docx"
            make_docx_body(
                source,
                '<w:p><w:ins w:id="1" w:author="Test"><w:r><w:rPr>'
                '<w:rFonts w:ascii="SutonnyMJ" w:hAnsi="SutonnyMJ" '
                'w:cs="SutonnyMJ"/></w:rPr><w:t>wbwØ©avq</w:t>'
                "</w:r></w:ins></w:p>",
            )
            written = convert_file(source, root / "out", formats=("md",))
            narrative = Path(written["md"]).read_text(encoding="utf-8")
            self.assertIn("নির্দ্বিধায়", narrative)

    def test_pdf_output_includes_long_paragraphs_and_tables(self):
        import pymupdf

        long_paragraph = "evsjv " * 1800
        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "long.docx"
            make_docx_body(
                source,
                '<w:p><w:r><w:rPr><w:rFonts w:ascii="SutonnyMJ" '
                'w:hAnsi="SutonnyMJ" w:cs="SutonnyMJ"/></w:rPr>'
                f"<w:t>{long_paragraph}</w:t></w:r></w:p>"
                '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/></w:tblPr>'
                "<w:tr><w:tc><w:p><w:r><w:rPr>"
                '<w:rFonts w:ascii="SutonnyMJ" w:hAnsi="SutonnyMJ" '
                'w:cs="SutonnyMJ"/></w:rPr><w:t>wbwØ©avq</w:t>'
                "</w:r></w:p></w:tc></w:tr></w:tbl>",
            )
            written = convert_file(source, root / "out", formats=("pdf",))
            with pymupdf.open(written["pdf"]) as document:
                text = "".join(page.get_text() for page in document)
            self.assertGreater(text.count("বাংলা"), 500)
            self.assertIn("নির্দ্বিধায়", text)

    def test_file_conversion_docx_markdown_word_and_pdf(self):
        import pymupdf

        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "sample.docx"
            make_sample_docx(source)
            written = convert_file(
                source, root / "out", formats=("md",), keep_latin=["DNA"]
            )
            md = Path(written["md"]).read_text(encoding="utf-8")
            self.assertIn("DNA", md)
            self.assertIn("নির্দ্বিধায়", md)

            written = convert_file(source, root / "out", formats=("docx",))
            docx = Path(written["docx"])
            self.assertTrue(docx.is_file())
            with zipfile.ZipFile(docx) as archive:
                xml = archive.read("word/document.xml").decode("utf-8")
                self.assertIn("নির্দ্বিধায়", xml)
                self.assertTrue(any(name.endswith(".odttf") for name in archive.namelist()))

            written = convert_file(source, root / "out", formats=("pdf",))
            pdf = Path(written["pdf"])
            self.assertTrue(pdf.is_file())
            with pymupdf.open(pdf) as document:
                text = "".join(page.get_text() for page in document)
            self.assertIn("নির্দ্বিধায়", text)

    def test_module_entry_point(self):
        result = subprocess.run(
            [sys.executable, "-m", "ansi2unicode"],
            input="wbwØ©avq\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("নির্দ্বিধায়", result.stdout)


if __name__ == "__main__":
    unittest.main()
