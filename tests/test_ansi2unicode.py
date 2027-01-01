# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ansi2unicode text and document conversion."""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

import ansi2unicode
from ansi2unicode import (
    convert_docx,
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


def make_png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_rich_docx(path: Path) -> None:
    font = '<w:rFonts w:ascii="SutonnyMJ" w:hAnsi="SutonnyMJ" w:cs="SutonnyMJ"/>'
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        f'<w:r><w:rPr>{font}<w:sz w:val="32"/></w:rPr>'
        "<w:t>evsjv</w:t></w:r></w:p>"
        f'<w:p><w:r><w:rPr>{font}<w:b/></w:rPr><w:t>wbwØ©avq</w:t></w:r>'
        f'<w:r><w:rPr>{font}<w:i/></w:rPr><w:t xml:space="preserve"> evsjv</w:t>'
        f'</w:r><w:r><w:rPr>{font}</w:rPr><w:footnoteReference w:id="1"/>'
        "</w:r></w:p>"
        '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
        "<w:tbl><w:tblPr><w:tblBorders><w:top w:val=\"single\"/>"
        "</w:tblBorders></w:tblPr><w:tr>"
        f'<w:tc><w:p><w:r><w:rPr>{font}</w:rPr><w:t>Pvu`</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:p><w:r><w:rPr>{font}</w:rPr><w:t>w`wm</w:t></w:r></w:p></w:tc>'
        "</w:tr><w:tr>"
        f'<w:tc><w:p><w:r><w:rPr>{font}</w:rPr><w:t>KvK</w:t></w:r></w:p></w:tc>'
        f'<w:tc><w:p><w:r><w:rPr>{font}</w:rPr><w:t>gvbyl</w:t></w:r></w:p></w:tc>'
        "</w:tr></w:tbl>"
        "<w:p><w:r><w:drawing>"
        '<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/'
        '2006/wordprocessingDrawing">'
        '<wp:extent cx="914400" cy="914400"/>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/'
        '2006/picture"><pic:pic xmlns:pic="http://schemas.openxmlformats.org/'
        'drawingml/2006/picture"><pic:blipFill><a:blip r:embed="rIdImg1"/>'
        "</pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline>"
        "</w:drawing></w:r></w:p>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
        '2006/relationships">'
        f"<w:body>{body}</w:body></w:document>"
    )
    footnotes = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">'
        '<w:footnote w:id="1"><w:p><w:r><w:rPr>'
        '<w:rFonts w:ascii="SutonnyMJ" w:hAnsi="SutonnyMJ" w:cs="SutonnyMJ"/>'
        "</w:rPr><w:t>bvU</w:t></w:r></w:p></w:footnote></w:footnotes>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
        archive.writestr("word/footnotes.xml", footnotes)
        archive.writestr("word/media/image1.png", make_png(120, 60))
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdImg1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/image" Target="media/image1.png"/>'
            "</Relationships>",
        )
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" ContentType="application/'
            'vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Override PartName="/word/document.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships '
            'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>',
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
            written = convert_file(source, root / "out")
            self.assertEqual(list(written), ["odt"])
            with zipfile.ZipFile(written["odt"]) as archive:
                content = archive.read("content.xml").decode("utf-8")
            self.assertIn("নির্দ্বিধায়", content)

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

    def test_file_conversion_docx_odt_word_and_pdf(self):
        import pymupdf

        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "sample.docx"
            make_sample_docx(source)
            written = convert_file(
                source, root / "out", keep_latin=["DNA"]
            )
            self.assertEqual(list(written), ["odt"])
            with zipfile.ZipFile(written["odt"]) as archive:
                content = archive.read("content.xml").decode("utf-8")
            self.assertIn("DNA", content)
            self.assertIn("নির্দ্বিধায়", content)

            for removed in ("epub", "md", "html"):
                with self.assertRaises(ValueError):
                    convert_file(source, root / "bad", formats=(removed,))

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

    def test_docx_defaults_to_odt_and_writes_valid_package(self):
        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "rich.docx"
            make_rich_docx(source)
            written = convert_file(source, root / "out")
            self.assertEqual(list(written), ["odt"])
            odt = Path(written["odt"])
            self.assertEqual(odt.name, "rich_unicode.odt")
            self.assertTrue(odt.is_file())
            with zipfile.ZipFile(odt) as archive:
                names = archive.namelist()
                self.assertEqual(names[0], "mimetype")
                self.assertEqual(
                    archive.getinfo("mimetype").compress_type,
                    zipfile.ZIP_STORED,
                )
                self.assertEqual(
                    archive.read("mimetype"),
                    b"application/vnd.oasis.opendocument.text",
                )
                for part in (
                    "content.xml",
                    "styles.xml",
                    "meta.xml",
                    "settings.xml",
                    "META-INF/manifest.xml",
                ):
                    self.assertIn(part, names)
                    ET.fromstring(archive.read(part))
                self.assertIn("Pictures/image1.png", names)
                self.assertIn(
                    "Fonts/NotoSerifBengaliW94-Regular.ttf", names
                )
                self.assertIn("Fonts/NotoSerifBengaliW94-Bold.ttf", names)
                manifest = archive.read("META-INF/manifest.xml").decode("utf-8")
                self.assertIn(
                    'manifest:full-path="Pictures/image1.png"', manifest
                )
                self.assertIn('manifest:media-type="image/png"', manifest)
                self.assertIn(
                    'manifest:media-type="application/x-font-ttf"', manifest
                )
                content = archive.read("content.xml").decode("utf-8")
                self.assertIn("বাংলা", content)
                self.assertIn("নির্দ্বিধায়", content)
                self.assertIn("চাঁদ", content)
                self.assertIn("নাট", content)
                self.assertIn("<text:note ", content)
                self.assertIn('text:note-class="footnote"', content)
                self.assertIn('text:outline-level="1"', content)
                self.assertIn("<table:table ", content)
                self.assertIn("<draw:image ", content)
                self.assertIn('text:style-name="DASPageBreak"', content)
                root_el = ET.fromstring(content)
                ns = {
                    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
                    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
                    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
                }
                self.assertEqual(len(root_el.findall(f".//{{{ns['text']}}}h", ns)), 1)
                self.assertEqual(len(root_el.findall(f".//{{{ns['text']}}}note", ns)), 1)
                cells = root_el.findall(f".//{{{ns['table']}}}table-cell", ns)
                self.assertGreaterEqual(len(cells), 4)
                self.assertEqual(
                    len(root_el.findall(f".//{{{ns['draw']}}}image", ns)), 1
                )
                styles = archive.read("styles.xml").decode("utf-8")
                self.assertIn(
                    'style:font-name="Noto Serif Bengali W94"', styles
                )
                self.assertIn('fo:break-before="page"', styles)
                self.assertIn('fo:text-align="justify"', styles)

            with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp2:
                root2 = Path(tmp2)
                source2 = root2 / "sample.docx"
                make_sample_docx(source2)
                kept = convert_file(source2, root2 / "out", formats=("docx",))
                self.assertEqual(list(kept), ["docx"])
                self.assertTrue(Path(kept["docx"]).is_file())
                default_docx = convert_docx(source2, root2 / "out2")
                self.assertEqual(list(default_docx), ["odt"])
                self.assertTrue(Path(default_docx["odt"]).is_file())

    def test_cli_docx_defaults_to_odt(self):
        with tempfile.TemporaryDirectory(prefix="ansi2unicode_") as tmp:
            root = Path(tmp)
            source = root / "sample.docx"
            make_sample_docx(source)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ansi2unicode",
                    str(source),
                    "-o",
                    str(root / "out"),
                ],
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            output = Path(result.stdout.strip().splitlines()[-1])
            self.assertEqual(output.suffix, ".odt")
            self.assertTrue(output.is_file())
            explicit = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ansi2unicode",
                    str(source),
                    "-f",
                    "odt",
                    "docx",
                    "-o",
                    str(root / "both"),
                ],
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
            )
            self.assertEqual(explicit.returncode, 0, explicit.stderr)
            self.assertTrue((root / "both" / "sample_unicode.odt").is_file())
            self.assertTrue((root / "both" / "sample_unicode.docx").is_file())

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
