# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Document conversion: PDF / DOCX in, PDF / DOCX / EPUB / MD / HTML out.

Original clean-room implementation from the documented behaviour.
Word input converted to Word is done in place, so styles, spacing,
alignment, page setup, tables, pictures, headers, footers and
footnotes stay as they were; only Classic ANSI runs change. PDF input
is measured (body size, text edges, page size, block positions,
tables, footnotes, page numbers) and rebuilt at that layout.
Bundled specialized Noto Serif Bengali W94 fonts (OFL) are
embedded by default; font_dir= or
ANSI2UNICODE_FONT_DIR overrides them.
"""

from __future__ import annotations

import base64
import glob
import html as html_mod
import os
import re
import tempfile
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from ._convert import convert_text, keep_latin_words
from .docxexport import DIGITS_FONT, FONT_NAME, _obfuscate

__all__ = ["convert_file", "convert_pdf", "convert_docx"]

_FORMATS = ("pdf", "docx", "epub", "md", "html")
_BENGALI = re.compile(r"[ঀ-৿]")
_BN_DIGITS = "০১২৩৪৫৬৭৮৯"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_FONT_DIR = Path(__file__).parent / "fonts"


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    size: float = 0.0
    vert: str = None
    note: object = None


@dataclass
class Block:
    kind: str  # heading | para | table | image | pagebreak | footnote
    runs: list = field(default_factory=list)
    level: int = 0
    align: str = ""
    rows: list = field(default_factory=list)
    cells: list = field(default_factory=list)  # [[{text,colspan,rowspan}]]
    grid: bool = True
    image: bytes = b""
    image_ext: str = "png"
    image_path: str = ""
    page: int = 1
    y: float = 0.0
    x0: float = 0.0
    space_before: float = 0.0
    indent: float = 0.0
    number: str = None
    mark: str = ""
    note_id: object = None
    bbox: object = None

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass
class Document:
    blocks: list = field(default_factory=list)
    page_width: float = 595.0
    page_height: float = 842.0
    margin_left: float = 72.0
    margin_right: float = 72.0
    margin_top: float = 72.0
    margin_bottom: float = 72.0
    body_size: float = 12.0
    title: str = ""
    footnotes: dict = field(default_factory=dict)
    page_colour: str = ""
    has_page_numbers: bool = False
    source: str = ""
    model: object = None
    source_pages: int = 0


# ------------------------------------------------------------------ fonts

def _find_fonts(font_dir=None):
    """(regular, bold, digits, digits_bold) paths.

    Search order: font_dir, env, bundled W94, system."""
    dirs = []
    if font_dir:
        dirs.append(Path(font_dir))
    if os.environ.get("ANSI2UNICODE_FONT_DIR"):
        dirs.append(Path(os.environ["ANSI2UNICODE_FONT_DIR"]))
    dirs.append(_FONT_DIR)

    def pick(patterns):
        for directory in dirs:
            for pattern in patterns:
                hits = sorted(glob.glob(str(directory / pattern)))
                if hits:
                    return hits[0]
        for pattern in patterns:
            hits = sorted(glob.glob(f"/usr/share/fonts/**/{pattern}",
                                    recursive=True))
            if hits:
                return hits[0]
        return None

    # Specialized bundled W94 fonts first; a font_dir/env directory is
    # searched before the bundled one, so an override still wins.
    regular = pick(["NotoSerifBengaliW94-Regular.ttf",
                    "NotoSerifBengali-Regular.ttf", "*Bengali-Regular.ttf",
                    "*Bengali*.ttf"])
    bold = pick(["NotoSerifBengaliW94-Bold.ttf",
                 "NotoSerifBengali-Bold.ttf",
                 "*Bengali-Bold.ttf"]) or regular
    digits = pick(["NotoSerifBengaliW94Digits-Regular.ttf",
                   "NotoSerifBengaliDigits-Regular.ttf",
                   "*Digits-Regular.ttf", "*Digits*.ttf"])
    digits_bold = pick(["NotoSerifBengaliW94Digits-Bold.ttf",
                        "NotoSerifBengaliDigits-Bold.ttf",
                        "*Digits-Bold.ttf"]) or digits
    return regular, bold, digits, digits_bold


def _check_formats(formats, default):
    if formats is None:
        return (default,)
    if isinstance(formats, str):
        formats = re.split(r"[,\s]+", formats.strip())
    out = []
    for fmt in formats:
        fmt = str(fmt).strip().lower().lstrip(".")
        if fmt == "markdown":
            fmt = "md"
        if not fmt:
            continue
        if fmt not in _FORMATS:
            raise ValueError(f"unknown format: {fmt!r} (use {', '.join(_FORMATS)})")
        if fmt not in out:
            out.append(fmt)
    if not out:
        raise ValueError("no output format given (use pdf, docx, epub, md or html)")
    return tuple(out)


def _bn(text):
    return "".join(_BN_DIGITS[int(c)] if c.isdigit() else c for c in str(text))


# ---------------------------------------------------------------- PDF in

def _line_runs(line):
    from ._common import span_text
    runs = []
    for span in line["spans"]:
        text = span_text(span)
        if not text:
            continue
        runs.append(Run(text,
                        bold="Bold" in span["font"] or bool(span.get("flags", 0) & 16),
                        italic="Italic" in span["font"] or bool(span.get("flags", 0) & 2),
                        size=span["size"],
                        vert="superscript" if span.get("sup") else None,
                        note=span.get("note")))
    return runs


def _read_pdf(src, keep_latin):
    try:
        import pymupdf
    except ImportError as error:
        raise RuntimeError(
            "PDF support needs PyMuPDF: pip install 'ansi2unicode[documents]'"
        ) from error
    from ._common import Layout
    from .blocks import plain_line, read_blocks, unspace
    doc = Document(source="pdf")
    with tempfile.TemporaryDirectory() as tmp:
        with keep_latin_words(keep_latin):
            with pymupdf.open(src) as pdf:
                if len(pdf) == 0:
                    raise ValueError("no SutonnyMJ text found in this PDF")
                doc.source_pages = len(pdf)
                layout = Layout(pdf)
                if not layout.has_mj:
                    raise ValueError(
                        "no SutonnyMJ text found in this PDF; it may already "
                        "be Unicode, use another font, or be a scan")
                doc.page_width, doc.page_height = layout.page_w, layout.page_h
                doc.body_size = layout.body_size
                doc.margin_left = max(24.0, layout.body_l)
                doc.margin_right = max(24.0, layout.page_w - layout.body_r)
                # Page colour: a full-page filled rectangle.
                for drawing in pdf[0].get_drawings():
                    rect = drawing["rect"]
                    if rect.width > layout.page_w * 0.9 and \
                            rect.height > layout.page_h * 0.9 and \
                            drawing.get("fill"):
                        r, g, b = drawing["fill"][:3]
                        if (r, g, b) != (1, 1, 1):
                            doc.page_colour = "%02X%02X%02X" % (
                                int(r * 255), int(g * 255), int(b * 255))
                raw_blocks = read_blocks(pdf, layout, tmp)
                for raw in raw_blocks:
                    kind = raw["kind"]
                    if kind == "pagebreak":
                        if raw.get("number"):
                            doc.has_page_numbers = True
                        doc.blocks.append(Block(
                            "pagebreak", page=raw["page"] + 1,
                            number=raw.get("number")))
                    elif kind == "image":
                        path = raw["path"]
                        doc.blocks.append(Block(
                            "image", image=Path(path).read_bytes(),
                            image_ext=Path(path).suffix.lstrip(".") or "png",
                            page=raw["page"] + 1, y=raw.get("y", 0),
                            bbox=raw.get("bbox")))
                    elif kind == "table":
                        cells, rows = [], []
                        for row in raw["rows"]:
                            cell_row, text_row = [], []
                            for cell in row:
                                text = " ".join(
                                    plain_line(l) for l in cell["lines"]).strip()
                                cell_row.append({"text": text, "colspan": 1,
                                                 "rowspan": 1})
                                text_row.append(text)
                            cells.append(cell_row)
                            rows.append(text_row)
                        doc.blocks.append(Block(
                            "table", rows=rows, cells=cells,
                            grid=raw.get("ruled", True),
                            page=raw["page"] + 1, y=raw.get("y", 0),
                            bbox=raw.get("bbox")))
                    elif kind == "footnote":
                        runs = []
                        for line in raw["lines"]:
                            runs.extend(_line_runs(line))
                        doc.footnotes[str(raw["id"])] = runs
                        doc.blocks.append(Block(
                            "footnote", runs=runs, mark=raw["mark"],
                            note_id=raw["id"], page=raw["page"] + 1,
                            y=raw.get("y", 0)))
                    elif kind == "h":
                        runs = []
                        for line in raw["lines"]:
                            runs.extend(_line_runs(line))
                        if raw.get("spaced"):
                            text = unspace("".join(r.text for r in runs))
                            size = max((r.size for r in runs), default=0)
                            runs = [Run(text, bold=True, size=size)]
                        size = max((r.size for r in runs), default=doc.body_size)
                        level = 1 if size >= doc.body_size * 1.5 else 2
                        doc.blocks.append(Block(
                            "heading", runs=runs, level=level, align="center",
                            page=raw["page"] + 1, y=raw.get("y", 0)))
                    else:  # paragraph: join lines with spaces
                        runs = []
                        for i, line in enumerate(raw["lines"]):
                            line_runs = _line_runs(line)
                            if i and runs and line_runs and \
                                    not runs[-1].text.endswith((" ", "-")):
                                runs.append(Run(" ", size=line_runs[0].size))
                            runs.extend(line_runs)
                        if not "".join(r.text for r in runs).strip():
                            continue
                        first = raw["lines"][0]
                        align = ""
                        centre = (first["x0"] + first["x1"]) / 2
                        if abs(centre - doc.page_width / 2) < 24 and \
                                first["x0"] > layout.body_l + 24:
                            align = "center"
                        doc.blocks.append(Block(
                            "para", runs=runs, align=align,
                            page=raw["page"] + 1, y=raw.get("y", 0),
                            x0=first["x0"],
                            indent=max(0.0, first["x0"] - layout.body_l)
                            if len(raw["lines"]) > 1 else 0.0))
    # Drop a trailing page break.
    while doc.blocks and doc.blocks[-1].kind == "pagebreak":
        doc.blocks.pop()
    doc.title = next((b.text for b in doc.blocks if b.kind == "heading"), "")
    return doc


# ---------------------------------------------------------------- DOCX in

def _docx_parts(src):
    with zipfile.ZipFile(src) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _read_docx(src, keep_latin, scale=0.9):
    from . import docxrender
    parts = _docx_parts(src)
    if "word/document.xml" not in parts:
        raise ValueError("not a Word .docx file (no word/document.xml)")
    if not _is_already_unicode_docx(parts):
        # Read the document as the in-place Word conversion would
        # write it (split runs merged, Classic ANSI runs converted and
        # scaled), so exporting the original and exporting the
        # converted .docx give the same e-book and Markdown.
        parts = _converted_parts(parts, scale, keep_latin)
    doc = Document(source="docx")
    with tempfile.TemporaryDirectory() as tmp:
        with keep_latin_words(keep_latin):
            model = docxrender.build_model(parts, tmp)
            doc.model = model
            doc.page_width = model["page_width"]
            doc.page_height = model["page_height"]
            doc.margin_left = model["margins"]["left"]
            doc.margin_right = model["margins"]["right"]
            doc.margin_top = model["margins"]["top"]
            doc.margin_bottom = model["margins"]["bottom"]
            doc.body_size = docxrender._body_size(model)
            for nid, paras in model["footnotes"].items():
                runs = []
                for para in paras:
                    for run in para["runs"]:
                        runs.append(Run(run.get("text", ""),
                                        run.get("bold", False),
                                        run.get("italic", False),
                                        run.get("size", 0.0),
                                        run.get("vert")))
                doc.footnotes[str(nid)] = runs
            empty = 0
            for block in model["blocks"]:
                if block["kind"] == "pagebreak":
                    doc.blocks.append(Block("pagebreak"))
                    empty = 0
                    continue
                if block["kind"] == "table":
                    cells, rows = [], []
                    for row in block["rows"]:
                        cell_row, text_row = [], []
                        for cell in row:
                            text = " ".join(
                                docxrender.para_text(p)
                                for p in docxrender._paragraphs(
                                    cell["blocks"])).strip()
                            cell_row.append({"text": text,
                                             "colspan": cell.get("colspan", 1),
                                             "rowspan": cell.get("rowspan", 1)})
                            text_row.append(text)
                        cells.append(cell_row)
                        rows.append(text_row)
                    doc.blocks.append(Block("table", rows=rows, cells=cells,
                                            grid=block.get("grid", False),
                                            space_before=empty * doc.body_size * 1.6))
                    empty = 0
                    continue
                text = docxrender.para_text(block)
                if not text.strip() and not block.get("pictures"):
                    empty += 1
                    continue
                runs = [Run(r.get("text", ""), r.get("bold", False),
                            r.get("italic", False), r.get("size", 0.0),
                            r.get("vert"), r.get("note"))
                        for r in block["runs"]]
                size = max((r.size for r in runs), default=0)
                level = block.get("level", 0)
                if not level and size >= doc.body_size * 1.4 and text.strip():
                    level = 1
                kind = "heading" if level else "para"
                doc.blocks.append(Block(
                    kind, runs=runs, level=level or 1,
                    align=block.get("align", ""),
                    space_before=empty * doc.body_size * 1.6 +
                    block.get("space_before", 0),
                    indent=block.get("first_indent", 0)))
                empty = 0
                for picture in block.get("pictures", []):
                    doc.blocks.append(Block(
                        "image", image=Path(picture).read_bytes(),
                        image_ext=Path(picture).suffix.lstrip(".") or "png",
                        image_path=picture))
    doc.title = next((b.text for b in doc.blocks if b.kind == "heading"), "")
    return doc


def _is_already_unicode_docx(parts):
    raw = parts.get("word/document.xml", b"").decode("utf-8", "ignore")
    return bool(_BENGALI.search(raw)) and "SutonnyMJ" not in raw


# ------------------------------------------------------- DOCX in-place

_ZERO_WIDTH = {f"{_W}proofErr", f"{_W}bookmarkStart", f"{_W}bookmarkEnd",
               f"{_W}commentRangeStart", f"{_W}commentRangeEnd",
               f"{_W}permStart", f"{_W}permEnd"}


def _merge_runs(root):
    """Merge adjacent runs with identical formatting holding only text,
    so a word split by spell-check marks converts as one word. Word
    puts a proofErr element between such runs; those marks (and other
    zero-width markers between merged runs) are dropped."""
    for parent in list(root.iter()):
        index = 0
        children = list(parent)
        while index < len(children) - 1:
            a = children[index]
            if a.tag != f"{_W}r" or not all(
                    c.tag in (f"{_W}rPr", f"{_W}t") for c in a):
                index += 1
                continue
            # Next run sibling, allowing zero-width markers between.
            nxt = index + 1
            while nxt < len(children) and children[nxt].tag in _ZERO_WIDTH:
                nxt += 1
            if nxt >= len(children):
                break
            b = children[nxt]
            if b.tag != f"{_W}r" or not all(
                    c.tag in (f"{_W}rPr", f"{_W}t") for c in b):
                index += 1
                continue
            a_pr = ET.tostring(a.find(f"{_W}rPr")) \
                if a.find(f"{_W}rPr") is not None else b""
            b_pr = ET.tostring(b.find(f"{_W}rPr")) \
                if b.find(f"{_W}rPr") is not None else b""
            a_t, b_t = a.find(f"{_W}t"), b.find(f"{_W}t")
            if a_pr == b_pr and a_t is not None and b_t is not None:
                a_t.text = (a_t.text or "") + (b_t.text or "")
                for child in children[index + 1:nxt + 1]:
                    parent.remove(child)
                children = list(parent)
                continue
            index += 1


def _font_slots(rpr):
    """{ascii, hAnsi, cs, eastAsia} font names from an rPr, or {}."""
    if rpr is None:
        return {}
    fonts = rpr.find(f"{_W}rFonts")
    if fonts is None:
        return {}
    return {attr: fonts.get(f"{_W}{attr}")
            for attr in ("ascii", "hAnsi", "cs", "eastAsia")
            if fonts.get(f"{_W}{attr}")}


def _run_font(run_el):
    slots = _font_slots(run_el.find(f"{_W}rPr"))
    return slots.get("ascii") or slots.get("cs") or \
        slots.get("hAnsi") or ""


class _StyleFonts:
    """Effective font/size of a run, through character and paragraph
    styles and the document defaults in styles.xml."""

    def __init__(self, styles_data):
        self.by_id = {}
        self.defaults = {}
        if not styles_data:
            return
        try:
            root = ET.fromstring(styles_data)
        except ET.ParseError:
            return
        defaults = root.find(f"{_W}docDefaults/{_W}rPrDefault/{_W}rPr")
        self.defaults = self._props(defaults)
        for style in root.findall(f"{_W}style"):
            sid = style.get(f"{_W}styleId")
            if not sid:
                continue
            based = style.find(f"{_W}basedOn")
            self.by_id[sid] = (
                based.get(f"{_W}val") if based is not None else None,
                self._props(style.find(f"{_W}rPr")))

    @staticmethod
    def _props(rpr):
        props = {"fonts": _font_slots(rpr)}
        if rpr is not None:
            sz = rpr.find(f"{_W}sz")
            if sz is None:
                sz = rpr.find(f"{_W}szCs")
            if sz is not None and sz.get(f"{_W}val"):
                props["size"] = int(sz.get(f"{_W}val"))
        return props

    def _chain(self, sid):
        seen = set()
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            based, props = self.by_id[sid]
            yield props
            sid = based

    def effective(self, run_el, para_style_id):
        """(font slots, size in half-points or None) for a run."""
        rpr = run_el.find(f"{_W}rPr")
        layers = [self._props(rpr)]
        if rpr is not None:
            char_style = rpr.find(f"{_W}rStyle")
            if char_style is not None:
                layers.extend(self._chain(char_style.get(f"{_W}val")))
        layers.extend(self._chain(para_style_id))
        layers.append(self.defaults)
        slots, size = {}, None
        for layer in layers:
            for attr, value in layer.get("fonts", {}).items():
                slots.setdefault(attr, value)
            if size is None:
                size = layer.get("size")
        return slots, size


def _is_mj_slots(slots):
    """True when the run's text is set in an MJ font: the Latin font
    is MJ, or there is no Latin font and the complex-script font is.
    A Latin font with only the cs slot in MJ is Latin text."""
    latin = slots.get("ascii") or slots.get("hAnsi")
    if latin:
        return "MJ" in latin
    return "MJ" in (slots.get("cs") or "")


def _set_run_font(run_el, family, scale, bold_hint=False, base_size=None):
    rpr = run_el.find(f"{_W}rPr")
    if rpr is None:
        rpr = ET.Element(f"{_W}rPr")
        run_el.insert(0, rpr)
    fonts = rpr.find(f"{_W}rFonts")
    if fonts is None:
        fonts = ET.SubElement(rpr, f"{_W}rFonts")
    for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
        fonts.set(f"{_W}{attr}", family)
    # Complex-script size/bold/italic mirror the Latin ones, scaled.
    for latin, cs in (("sz", "szCs"), ("b", "bCs"), ("i", "iCs")):
        latin_el = rpr.find(f"{_W}{latin}")
        cs_el = rpr.find(f"{_W}{cs}")
        if latin == "sz":
            if latin_el is not None and latin_el.get(f"{_W}val"):
                base = int(latin_el.get(f"{_W}val"))
            elif base_size:
                base = base_size
            else:
                base = 24
            value = str(max(2, round(base * scale)))
            if latin_el is None:
                latin_el = ET.SubElement(rpr, f"{_W}sz")
            latin_el.set(f"{_W}val", value)
            if cs_el is None:
                cs_el = ET.SubElement(rpr, f"{_W}szCs")
            cs_el.set(f"{_W}val", value)
        elif latin_el is not None and cs_el is None:
            ET.SubElement(rpr, f"{_W}{cs}")
    return rpr


def _convert_xml_part(data, scale, keep_latin, is_header_footer=False,
                      styles_data=None):
    """Convert Classic ANSI runs in one WordprocessingML part in place.
    Returns (bytes, changed, page_field_was_mj)."""
    from .docxinput import TBLPR_ORDER, _page_field_runs
    root = ET.fromstring(data)
    _merge_runs(root)
    styles = _StyleFonts(styles_data)
    # Paragraph style of each run (for style-inherited MJ fonts).
    para_style = {}
    for para in root.iter(f"{_W}p"):
        ppr = para.find(f"{_W}pPr")
        style_el = ppr.find(f"{_W}pStyle") if ppr is not None else None
        sid = style_el.get(f"{_W}val") if style_el is not None else None
        for run_el in para.iter(f"{_W}r"):
            para_style[id(run_el)] = sid
    page_field_runs = set()
    page_field_was_mj = False
    if is_header_footer:
        for run_el in _page_field_runs(root):
            page_field_runs.add(id(run_el))
            slots, _size = styles.effective(
                run_el, para_style.get(id(run_el)))
            if _is_mj_slots(slots):
                page_field_was_mj = True
    changed = False
    mj_runs = {}          # id(run) -> (run, effective size)
    for run_el in root.iter(f"{_W}r"):
        if id(run_el) in page_field_runs and page_field_was_mj:
            continue
        slots, size = styles.effective(run_el, para_style.get(id(run_el)))
        if _is_mj_slots(slots):
            mj_runs[id(run_el)] = (run_el, size)

    def clean(text):
        return (text or "").replace("\u200d", "").replace("\u200c", "")

    def text_nodes(run_el):
        return [node for node in run_el.iter(f"{_W}t")]

    def is_text_only(run_el):
        return all(c.tag in (f"{_W}rPr", f"{_W}t") for c in run_el) \
            and bool(text_nodes(run_el)) \
            and not _BENGALI.search(
                "".join(node.text or "" for node in text_nodes(run_el)))

    with keep_latin_words(keep_latin):
        # Convert consecutive MJ runs as one text, so a pre-base vowel
        # sign or reph split from its consonant by a formatting change
        # still lands in logical order; the result is sliced back
        # across the runs at the old boundaries.
        grouped = set()
        for parent in root.iter():
            group = []

            def flush(group=group):
                if not group:
                    return
                raw = ["".join(clean(node.text)
                               for node in text_nodes(run_el))
                       for run_el in group]
                whole = convert_text("".join(raw))
                pieces = [whole] if len(raw) == 1 else \
                    [convert_text(text) for text in raw]
                if whole != "".join(pieces):
                    # Slice back at the old boundaries, moved so no
                    # boundary falls inside a Bengali cluster (before
                    # a combining sign, after a hasanta).
                    cuts, at = [], 0
                    for piece in pieces[:-1]:
                        at += len(piece)
                        while 0 < at < len(whole) and (
                                unicodedata.category(whole[at])
                                in ("Mn", "Mc", "Me")
                                or whole[at - 1] in "্‍"):
                            at += 1
                        cuts.append(at)
                    pieces, at = [], 0
                    for cut in cuts + [len(whole)]:
                        pieces.append(whole[at:cut])
                        at = cut
                for run_el, text in zip(group, pieces):
                    nodes = text_nodes(run_el)
                    nodes[0].text = text
                    nodes[0].set(
                        "{http://www.w3.org/XML/1998/namespace}space",
                        "preserve")
                    for node in nodes[1:]:
                        node.text = ""
                    grouped.add(id(run_el))
                group.clear()

            for child in parent:
                if child.tag in _ZERO_WIDTH and group:
                    continue
                if child.tag == f"{_W}r" and id(child) in mj_runs \
                        and is_text_only(child):
                    group.append(child)
                else:
                    flush()
            flush()
        for run_el, size in mj_runs.values():
            if id(run_el) not in grouped:
                for node in text_nodes(run_el):
                    if node.text and not _BENGALI.search(node.text):
                        node.text = convert_text(clean(node.text))
                        node.set(
                            "{http://www.w3.org/XML/1998/namespace}space",
                            "preserve")
            _set_run_font(run_el, FONT_NAME, scale, base_size=size)
            changed = True
        if page_field_was_mj:
            for run_el in root.iter(f"{_W}r"):
                if id(run_el) in page_field_runs:
                    _slots, size = styles.effective(
                        run_el, para_style.get(id(run_el)))
                    _set_run_font(run_el, DIGITS_FONT, scale,
                                  base_size=size)
                    changed = True
    # No MJ font name is left anywhere in the part: paragraph marks
    # (pPr/rPr), Latin runs whose complex-script slot named an MJ
    # font, table properties and the like get the Bengali font in
    # that slot; their text is untouched.
    for fonts in root.iter(f"{_W}rFonts"):
        for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
            value = fonts.get(f"{_W}{attr}")
            if value and "MJ" in value:
                fonts.set(f"{_W}{attr}", FONT_NAME)
                changed = True
    if not changed:
        return data, False, page_field_was_mj
    # Exact line spacing on converted paragraphs without pictures,
    # and cell padding in tables that contain such paragraphs.
    for para in root.iter(f"{_W}p"):
        if para.find(f".//{_W}drawing") is not None or \
                para.find(f".//{_W}pict") is not None:
            continue
        sizes = []
        for run_el in para.iter(f"{_W}r"):
            if _run_font(run_el) == FONT_NAME:
                rpr = run_el.find(f"{_W}rPr")
                sz = rpr.find(f"{_W}sz") if rpr is not None else None
                if sz is not None and sz.get(f"{_W}val"):
                    sizes.append(int(sz.get(f"{_W}val")) / 2)
        if not sizes:
            continue
        ppr = para.find(f"{_W}pPr")
        if ppr is None:
            ppr = ET.Element(f"{_W}pPr")
            para.insert(0, ppr)
        spacing = ppr.find(f"{_W}spacing")
        if spacing is None:
            spacing = ET.SubElement(ppr, f"{_W}spacing")
        spacing.set(f"{_W}line", str(round(max(sizes) * 1.45 * 20)))
        spacing.set(f"{_W}lineRule", "exact")
    for tbl in root.iter(f"{_W}tbl"):
        exact = any(s.get(f"{_W}lineRule") == "exact"
                    for s in tbl.iter(f"{_W}spacing"))
        if not exact:
            continue
        tblpr = tbl.find(f"{_W}tblPr")
        if tblpr is None:
            tblpr = ET.Element(f"{_W}tblPr")
            tbl.insert(0, tblpr)
        mar = tblpr.find(f"{_W}tblCellMar")
        if mar is None:
            mar = ET.Element(f"{_W}tblCellMar")
            # Insert in schema order.
            rank = TBLPR_ORDER.index("tblCellMar")
            pos = len(list(tblpr))
            for i, child in enumerate(tblpr):
                tag = child.tag.split("}")[-1]
                if tag in TBLPR_ORDER and TBLPR_ORDER.index(tag) > rank:
                    pos = i
                    break
            tblpr.insert(pos, mar)
        for side in ("top", "bottom"):
            el = mar.find(f"{_W}{side}")
            if el is None:
                el = ET.Element(f"{_W}{side}")
                # top before bottom; keep other sides' relative order.
                if side == "top":
                    mar.insert(0, el)
                else:
                    mar.append(el)
            el.set(f"{_W}w", "60")
            el.set(f"{_W}type", "dxa")
    ET.register_namespace("w", _W.strip("{}"))
    ET.register_namespace("r", _R.strip("{}"))
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True), \
        True, page_field_was_mj


def _embed_fonts_in_docx(parts, font_dir):
    """Embed regular/bold/digits fonts (obfuscated) into docx parts."""
    regular, bold, digits, digits_bold = _find_fonts(font_dir)
    fonts = [(FONT_NAME, "embedRegular", regular),
             (FONT_NAME, "embedBold", bold),
             (DIGITS_FONT, "embedRegular", digits),
             (DIGITS_FONT, "embedBold", digits_bold)]
    # fontTable.xml
    if "word/fontTable.xml" in parts:
        table_root = ET.fromstring(parts["word/fontTable.xml"])
    else:
        table_root = ET.Element(f"{_W}fonts")
    rels_root = None
    if "word/_rels/document.xml.rels" in parts:
        rels_root = ET.fromstring(parts["word/_rels/document.xml.rels"])
    else:
        rels_root = ET.Element(
            "{http://schemas.openxmlformats.org/package/2006/relationships}"
            "Relationships")
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    existing_ids = {rel.get("Id") for rel in rels_root}
    counter = 1
    font_no = 0
    by_family = {}
    for family, kind, path in fonts:
        if not path or not Path(path).exists():
            continue
        if family not in by_family:
            font_el = None
            for candidate in table_root.findall(f"{_W}font"):
                if candidate.get(f"{_W}name") == family:
                    font_el = candidate
                    break
            if font_el is None:
                font_el = ET.SubElement(table_root, f"{_W}font")
                font_el.set(f"{_W}name", family)
            by_family[family] = font_el
        if by_family[family].find(f"{_W}{kind}") is not None:
            continue
        font_no += 1
        while f"rIdFont{counter}" in existing_ids:
            counter += 1
        rid = f"rIdFont{counter}"
        counter += 1
        guid = str(uuid.uuid4()).upper()
        part_name = f"word/fonts/font{font_no}.odttf"
        while part_name in parts:
            font_no += 1
            part_name = f"word/fonts/font{font_no}.odttf"
        parts[part_name] = _obfuscate(Path(path).read_bytes(), guid)
        embed = ET.SubElement(by_family[family], f"{_W}{kind}")
        embed.set(f"{_R}id", rid)
        embed.set(f"{_W}fontKey", "{" + guid + "}")
        rel = ET.SubElement(rels_root, f"{rel_ns}Relationship")
        rel.set("Id", rid)
        rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/"
                        "2006/relationships/font")
        rel.set("Target", f"fonts/font{font_no}.odttf")
    ET.register_namespace("w", _W.strip("{}"))
    ET.register_namespace("r", _R.strip("{}"))
    parts["word/fontTable.xml"] = ET.tostring(
        table_root, encoding="UTF-8", xml_declaration=True)
    parts["word/_rels/document.xml.rels"] = ET.tostring(
        rels_root, encoding="UTF-8", xml_declaration=True)
    # Content types: fontTable override + odttf default.
    ct_ns = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    if "[Content_Types].xml" in parts:
        ct_root = ET.fromstring(parts["[Content_Types].xml"])
        if not any(el.get("Extension") == "odttf"
                   for el in ct_root.findall(f"{ct_ns}Default")):
            el = ET.SubElement(ct_root, f"{ct_ns}Default")
            el.set("Extension", "odttf")
            el.set("ContentType", "application/vnd.openxmlformats-"
                                  "officedocument.obfuscatedFont")
        if not any(el.get("PartName") == "/word/fontTable.xml"
                   for el in ct_root.findall(f"{ct_ns}Override")):
            el = ET.SubElement(ct_root, f"{ct_ns}Override")
            el.set("PartName", "/word/fontTable.xml")
            el.set("ContentType", "application/vnd.openxmlformats-"
                                  "officedocument.wordprocessingml."
                                  "fontTable+xml")
        parts["[Content_Types].xml"] = ET.tostring(
            ct_root, encoding="UTF-8", xml_declaration=True)
    # settings: embedTrueTypeFonts
    if "word/settings.xml" in parts:
        settings = ET.fromstring(parts["word/settings.xml"])
        if settings.find(f"{_W}embedTrueTypeFonts") is None:
            settings.insert(0, ET.Element(f"{_W}embedTrueTypeFonts"))
        parts["word/settings.xml"] = ET.tostring(
            settings, encoding="UTF-8", xml_declaration=True)
    return parts


def _converted_parts(parts, scale, keep_latin):
    """Word parts with every MJ run converted, as the in-place .docx
    conversion writes them (before fonts are embedded)."""
    parts = dict(parts)
    styles_data = parts.get("word/styles.xml")
    for name in list(parts):
        if re.match(r"word/(document|header\d*|footer\d*|footnotes|"
                    r"endnotes|comments)\.xml$", name):
            data, _changed, _mj = _convert_xml_part(
                parts[name], scale, keep_latin,
                is_header_footer=bool(re.match(r"word/(header|footer)",
                                               name)),
                styles_data=styles_data)
            parts[name] = data
    # Font names in styles and numbering: replace MJ slots only, so
    # a Latin style keeps its Latin font.
    for name in ("word/styles.xml", "word/numbering.xml"):
        if name not in parts:
            continue
        root = ET.fromstring(parts[name])
        changed = False
        for fonts in root.iter(f"{_W}rFonts"):
            for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
                value = fonts.get(f"{_W}{attr}")
                if value and "MJ" in value:
                    fonts.set(f"{_W}{attr}", FONT_NAME)
                    changed = True
        if changed:
            ET.register_namespace("w", _W.strip("{}"))
            ET.register_namespace("r", _R.strip("{}"))
            parts[name] = ET.tostring(
                root, encoding="UTF-8", xml_declaration=True)
    # The MJ font itself is no longer used; drop its font-table entry
    # (the embedded Bengali fonts are added when writing a .docx).
    if "word/fontTable.xml" in parts:
        root = ET.fromstring(parts["word/fontTable.xml"])
        changed = False
        for font_el in root.findall(f"{_W}font"):
            if "MJ" in (font_el.get(f"{_W}name") or ""):
                root.remove(font_el)
                changed = True
        if changed:
            ET.register_namespace("w", _W.strip("{}"))
            ET.register_namespace("r", _R.strip("{}"))
            parts["word/fontTable.xml"] = ET.tostring(
                root, encoding="UTF-8", xml_declaration=True)
    return parts


def _convert_docx_inplace(src, path, scale, font_dir, keep_latin):
    parts = _converted_parts(_docx_parts(src), scale, keep_latin)
    parts = _embed_fonts_in_docx(parts, font_dir)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


# ---------------------------------------------------------------- writers

def _runs_md(runs, footnotes=None):
    out = []
    for run in runs:
        text = run.text
        text = text.replace("\\", "\\\\").replace("*", "\\*") \
            .replace("_", "\\_").replace("`", "\\`")
        if run.vert == "superscript" and text:
            text = f"<sup>{text}</sup>"
        elif run.vert == "subscript" and text:
            text = f"<sub>{text}</sub>"
        elif run.bold and run.italic and text.strip():
            text = f"***{text}***"
        elif run.bold and text.strip():
            text = f"**{text}**"
        elif run.italic and text.strip():
            text = f"*{text}*"
        out.append(text)
        if run.note is not None and footnotes:
            note_runs = footnotes.get(str(run.note), [])
            note_text = "".join(r.text for r in note_runs).strip()
            if note_text:
                out.append(f"<sup>{_bn(run.note)}</sup> {note_text}")
    return "".join(out)


def _write_md(doc, path, stem):
    lines, image_no = [], 0
    image_dir = path.parent / f"{stem}_unicode_images"
    for block in doc.blocks:
        if block.kind == "heading":
            lines.append("#" * max(1, min(6, block.level)) + " " +
                         _runs_md(block.runs))
        elif block.kind == "para":
            text = _runs_md(block.runs, doc.footnotes)
            text = re.sub(r"^[●•▪◦■▸►]\s*", "- ", text)
            if block.align == "center":
                text = f'<p align="center">{text}</p>'
            lines.append(text)
        elif block.kind == "table" and block.rows:
            # An HTML table: Markdown pipe tables would put a "|"
            # token between every pair of cells and lose merged
            # cells; raw HTML renders as a table and keeps the words.
            cells = block.cells or [[{"text": text} for text in row]
                                     for row in block.rows]
            opening = '<table class="grid">' if block.grid else "<table>"
            rows = []
            for row in cells:
                rendered = []
                for cell in row:
                    attrs = ""
                    if cell.get("colspan", 1) > 1:
                        attrs += f' colspan="{cell["colspan"]}"'
                    if cell.get("rowspan", 1) > 1:
                        attrs += f' rowspan="{cell["rowspan"]}"'
                    rendered.append(
                        f"<td{attrs}>{html_mod.escape(cell['text'])}</td>")
                rows.append("<tr>" + "".join(rendered) + "</tr>")
            lines.append(opening + "".join(rows) + "</table>")
        elif block.kind == "image":
            image_no += 1
            image_dir.mkdir(parents=True, exist_ok=True)
            name = f"image{image_no}.{block.image_ext}"
            (image_dir / name).write_bytes(block.image)
            lines.append(f"![]({stem}_unicode_images/{name})")
        elif block.kind == "footnote":
            continue  # already in place via its mark
        elif block.kind == "pagebreak":
            lines.append("---")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _runs_html(runs):
    out = []
    for run in runs:
        if run.note is not None and not run.text:
            out.append(f'<a epub:type="noteref" id="fnref{run.note}" '
                       f'href="#fn{run.note}"><sup>{_bn(run.note)}</sup></a>')
            continue
        text = html_mod.escape(run.text)
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        if run.vert == "superscript":
            text = f"<sup>{text}</sup>"
        elif run.vert == "subscript":
            text = f"<sub>{text}</sub>"
        out.append(text)
    return "".join(out)


def _block_html(block, image_src, doc):
    if block.kind == "heading":
        level = min(6, max(1, block.level))
        return f"<h{level}>{_runs_html(block.runs)}</h{level}>"
    if block.kind == "para":
        styles = []
        if block.align == "center":
            styles.append("text-align:center")
        if block.space_before:
            styles.append(f"margin-top:{block.space_before:.1f}pt")
        if block.indent:
            styles.append(f"text-indent:{block.indent:.1f}pt")
        style = f' style="{";".join(styles)}"' if styles else ""
        return f"<p{style}>{_runs_html(block.runs)}</p>"
    if block.kind == "table" and block.cells:
        rows = []
        for row in block.cells:
            cells = []
            for cell in row:
                attrs = ""
                if cell.get("colspan", 1) > 1:
                    attrs += f' colspan="{cell["colspan"]}"'
                if cell.get("rowspan", 1) > 1:
                    attrs += f' rowspan="{cell["rowspan"]}"'
                cells.append(f"<td{attrs}>{html_mod.escape(cell['text'])}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        cls = ' class="grid"' if block.grid else ""
        return f"<table{cls}>" + "".join(rows) + "</table>"
    if block.kind == "image":
        return f'<p><img src="{image_src(block)}" alt=""/></p>'
    return ""


_CSS = ("body{font-family:'Noto Serif Bengali W94',serif;line-height:1.6;"
        "text-align:justify}p{margin:0;text-indent:1.5em}"
        "h1,h2,h3{text-align:center;text-indent:0}"
        "table{border-collapse:collapse;margin:1em auto}"
        "td{padding:.3em .6em;vertical-align:top}"
        "table.grid td{border:1px solid #888}img{max-width:100%}")


def _font_face(font_path, bold=False):
    if not font_path or not Path(font_path).exists():
        return ""
    data = base64.b64encode(Path(font_path).read_bytes()).decode()
    weight = "font-weight:bold;" if bold else ""
    return ("@font-face{font-family:'Noto Serif Bengali W94';" + weight +
            f"src: url('data:font/ttf;base64,{data}')}}")


def _write_html(doc, path, font_dir):
    regular, bold, _digits, _digits_bold = _find_fonts(font_dir)

    def src(block):
        mime = "image/png" if block.image_ext == "png" else \
            f"image/{block.image_ext}"
        return f"data:{mime};base64," + \
            base64.b64encode(block.image).decode()

    pages, current = [], []
    for block in doc.blocks:
        if block.kind == "pagebreak":
            pages.append(current)
            current = []
        elif block.kind == "footnote":
            continue
        else:
            current.append(block)
    pages.append(current)
    page_html = []
    for blocks in pages:
        inner = "\n".join(_block_html(b, src, doc) for b in blocks)
        page_html.append(f'<section class="page">{inner}</section>')
    notes = ""
    if doc.footnotes:
        items = []
        for nid, runs in doc.footnotes.items():
            items.append(f'<aside epub:type="footnote" id="fn{nid}">'
                         f'<a href="#fnref{nid}">↩</a>'
                         f"<p>{_runs_html(runs)}</p></aside>")
        notes = "".join(items)
    bg = f"background:#{doc.page_colour};" if doc.page_colour else ""
    css = (_font_face(regular) + _font_face(bold, bold=True) + _CSS +
           f"@page{{size:{doc.page_width:.0f}pt {doc.page_height:.0f}pt;"
           "margin:0}"
           f".page{{width:{doc.page_width:.0f}pt;"
           f"min-height:{doc.page_height:.0f}pt;{bg}"
           f"padding:{doc.margin_top:.0f}pt {doc.margin_right:.0f}pt "
           f"{doc.margin_bottom:.0f}pt {doc.margin_left:.0f}pt;"
           "box-sizing:border-box;page-break-after:always;margin:auto}")
    page = ("<!DOCTYPE html>\n<html lang=\"bn\"><head><meta charset=\"utf-8\"/>"
            f"<title>{html_mod.escape(doc.title or 'Document')}</title>"
            f"<style>{css}</style></head><body>"
            + "\n".join(page_html) + notes +
            "<script>window.addEventListener('load',function(){"
            "document.body.dataset.ready='1';});</script>"
            "</body></html>")
    path.write_text(page, encoding="utf-8")


def _write_epub(doc, path, font_dir, title):
    # Word input: render from the Word model (chapters, footnotes,
    # empty-line spacing, picture shrinking all handled there).
    if doc.model is not None:
        from . import docxrender
        regular_dir = font_dir or os.environ.get("ANSI2UNICODE_FONT_DIR") \
            or str(_FONT_DIR)
        docxrender.export_epub(doc.model, str(path), regular_dir,
                               title=title)
        return
    from .epubexport import CSS, _web_image
    regular, bold, _digits, _digits_bold = _find_fonts(font_dir)
    title = title or doc.title or "Document"
    # Chapters at level-1 headings; page markers for printed pages.
    chapters, current = [], []
    for block in doc.blocks:
        if block.kind == "heading" and block.level <= 1 and \
                any(b.kind != "pagebreak" for b in current):
            chapters.append(current)
            current = [block]
        else:
            current.append(block)
    if current:
        chapters.append(current)
    if not chapters:
        chapters = [[]]
    files, manifest, spine, nav = {}, [], [], []
    image_no = [0]

    def image_src(block):
        image_no[0] += 1
        name = f"images/image{image_no[0]}"
        data, ext = block.image, "." + block.image_ext
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        try:
            data, ext = _web_image(tmp_path)
        except Exception:
            pass
        finally:
            os.unlink(tmp_path)
        name += ext
        files[f"OEBPS/{name}"] = data
        media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".png": "image/png", ".gif": "image/gif"}.get(ext, "image/png")
        manifest.append(f'<item id="img{image_no[0]}" href="{name}" '
                        f'media-type="{media}"/>')
        return "../" + name

    for index, blocks in enumerate(chapters, 1):
        parts, notes = [], []
        for block in blocks:
            if block.kind == "pagebreak":
                if block.number:
                    parts.append(
                        f'<span epub:type="pagebreak" id="page-{block.number}" '
                        f'title="{block.number}"></span>')
                continue
            if block.kind == "footnote":
                notes.append(block)
                continue
            parts.append(_block_html(block, image_src, doc))
        for block in notes:
            parts.append(
                f'<aside epub:type="footnote" id="fn{block.note_id}">'
                f'<a href="#fnref{block.note_id}">↩</a>'
                f"<p>{_runs_html(block.runs)}</p></aside>")
        heading = next((b.text for b in blocks if b.kind == "heading"),
                       title if index == 1 else f"Chapter {index}")
        files[f"OEBPS/text/chapter{index}.xhtml"] = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops" lang="bn"><head>'
            f"<title>{xml_escape(heading)}</title>"
            '<link rel="stylesheet" href="../style.css"/></head><body>'
            + "".join(parts) + "</body></html>").encode()
        manifest.append(f'<item id="ch{index}" href="text/chapter{index}.xhtml" '
                        'media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="ch{index}"/>')
        nav.append(f'<li><a href="text/chapter{index}.xhtml">'
                   f"{xml_escape(heading)}</a></li>")
    for name, font_path in (("regular", regular), ("bold", bold)):
        if font_path and Path(font_path).exists():
            files[f"OEBPS/fonts/{name}.ttf"] = Path(font_path).read_bytes()
            manifest.append(f'<item id="font-{name}" href="fonts/{name}.ttf" '
                            'media-type="font/ttf"/>')
    files["OEBPS/style.css"] = CSS.encode()
    manifest.append('<item id="css" href="style.css" media-type="text/css"/>')
    manifest.append('<item id="nav" href="nav.xhtml" '
                    'media-type="application/xhtml+xml" properties="nav"/>')
    files["OEBPS/nav.xhtml"] = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" lang="bn"><head>'
        f"<title>{xml_escape(title)}</title></head><body>"
        f'<nav epub:type="toc"><ol>{"".join(nav)}</ol></nav>'
        "</body></html>").encode()
    files["OEBPS/content.opf"] = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="bookid"><metadata '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="bookid">urn:uuid:{uuid.uuid4()}</dc:identifier>'
        f"<dc:title>{xml_escape(title)}</dc:title>"
        "<dc:language>bn</dc:language>"
        '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
        f'</metadata><manifest>{"".join(manifest)}</manifest>'
        f'<spine>{"".join(spine)}</spine></package>').encode()
    files["META-INF/container.xml"] = (
        '<?xml version="1.0"?>'
        '<container version="1.0" '
        'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles>'
        "</container>").encode()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"),
                         "application/epub+zip",
                         compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)


def _write_docx(doc, path, font_dir, scale):
    """Word output rebuilt at the source layout (PDF input)."""
    body_size = max(9.0, doc.body_size * scale)
    parts, image_parts, rels = [], {}, []
    image_no = 0
    first_on_page = True
    current_page = 1
    prev_y, prev_page = None, None
    for block in doc.blocks:
        if block.kind == "pagebreak":
            first_on_page = True
            prev_y = None
            continue
        if block.kind == "footnote":
            continue
        if first_on_page and block.page > current_page:
            # One pageBreakBefore per source page turned, including
            # blank pages in between; a table cannot carry one, so
            # its breaks go on empty paragraphs before it.
            breaks = block.page - current_page
            current_page = block.page
            if block.kind == "table":
                parts.extend(
                    "<w:p><w:pPr><w:pageBreakBefore/></w:pPr></w:p>"
                    for _ in range(breaks))
                first_on_page = False
            else:
                parts.extend(
                    "<w:p><w:pPr><w:pageBreakBefore/></w:pPr></w:p>"
                    for _ in range(breaks - 1))
        # Vertical position through measured spacing-before.
        space_before = block.space_before
        if block.y and prev_y is not None and block.page == prev_page:
            gap = block.y - prev_y - body_size * 1.45
            if gap > 2:
                space_before = max(space_before, gap)
        if block.y:
            prev_y, prev_page = block.y, block.page
        ppr_bits = []
        if first_on_page and block.page > 1:
            ppr_bits.append("<w:pageBreakBefore/>")
        first_on_page = False
        if block.kind in ("heading", "para"):
            size = body_size
            if block.kind == "heading":
                size = body_size * (1.7 if block.level == 1 else 1.35)
            elif block.runs and max(r.size for r in block.runs) > 0:
                size = max(8.0, max(r.size for r in block.runs) * scale) \
                    if doc.source == "pdf" else body_size
            align = {"center": "center", "right": "right"}.get(
                block.align, "both")
            spacing = f'<w:spacing w:before="{int(space_before * 20)}" ' \
                      f'w:line="{round(size * 1.45 * 20)}" ' \
                      'w:lineRule="exact"/>'
            ind = f'<w:ind w:firstLine="{int(block.indent * 20)}"/>' \
                if block.indent else ""
            ppr = ("<w:pPr>" + "".join(ppr_bits) + spacing + ind +
                   f'<w:jc w:val="{align}"/></w:pPr>')
            runs = []
            for run in block.runs:
                if run.note is not None and not run.text:
                    runs.append(
                        '<w:r><w:rPr><w:vertAlign w:val="superscript"/>'
                        f'</w:rPr><w:t>{_bn(run.note)}</w:t></w:r>')
                    continue
                rpr = (f'<w:rPr><w:rFonts w:ascii="{FONT_NAME}" '
                       f'w:hAnsi="{FONT_NAME}" w:cs="{FONT_NAME}"/>'
                       + ("<w:b/><w:bCs/>" if run.bold or
                          block.kind == "heading" else "")
                       + ("<w:i/><w:iCs/>" if run.italic else "")
                       + (f'<w:vertAlign w:val="{run.vert}"/>'
                          if run.vert else "")
                       + f'<w:sz w:val="{int(size * 2)}"/>'
                       + f'<w:szCs w:val="{int(size * 2)}"/></w:rPr>')
                runs.append(f'<w:r>{rpr}<w:t xml:space="preserve">'
                            f"{xml_escape(run.text)}</w:t></w:r>")
            parts.append("<w:p>" + ppr + "".join(runs) + "</w:p>")
        elif block.kind == "table" and block.cells:
            rows = []
            for row in block.cells:
                cells = []
                for cell in row:
                    tcpr = "<w:tcPr>"
                    if cell.get("colspan", 1) > 1:
                        tcpr += f'<w:gridSpan w:val="{cell["colspan"]}"/>'
                    if cell.get("rowspan", 1) > 1:
                        tcpr += '<w:vMerge w:val="restart"/>'
                    if block.grid:
                        tcpr += "<w:tcBorders>" + "".join(
                            f'<w:{edge} w:val="single" w:sz="4"/>'
                            for edge in ("top", "left", "bottom", "right")) \
                            + "</w:tcBorders>"
                    tcpr += ('<w:tcMar><w:top w:w="60" w:type="dxa"/>'
                             '<w:bottom w:w="60" w:type="dxa"/></w:tcMar>'
                             "</w:tcPr>")
                    cells.append(
                        f"<w:tc>{tcpr}<w:p><w:r>"
                        f'<w:rPr><w:rFonts w:ascii="{FONT_NAME}" '
                        f'w:cs="{FONT_NAME}"/>'
                        f'<w:sz w:val="{int(body_size * 2)}"/>'
                        f'<w:szCs w:val="{int(body_size * 2)}"/></w:rPr>'
                        f'<w:t xml:space="preserve">'
                        f"{xml_escape(cell['text'])}</w:t></w:r></w:p></w:tc>")
                rows.append("<w:tr>" + "".join(cells) + "</w:tr>")
            tblpr = '<w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
            parts.append("<w:tbl>" + tblpr + "".join(rows) + "</w:tbl>")
        elif block.kind == "image":
            image_no += 1
            ext = block.image_ext if block.image_ext in \
                ("png", "jpeg", "jpg", "gif") else "png"
            name = f"media/image{image_no}.{ext}"
            image_parts[f"word/{name}"] = block.image
            rid = f"rId{100 + image_no}"
            rels.append(
                f'<Relationship Id="{rid}" Type="http://schemas.'
                'openxmlformats.org/officeDocument/2006/relationships/'
                f'image" Target="{name}"/>')
            cx, cy = 4572000, 3429000
            if block.bbox is not None:
                cx = int((block.bbox.x1 - block.bbox.x0) * 12700)
                cy = int((block.bbox.y1 - block.bbox.y0) * 12700)
            parts.append(
                "<w:p><w:pPr>" + "".join(ppr_bits) + "</w:pPr><w:r>"
                "<w:drawing>"
                '<wp:inline xmlns:wp="http://schemas.openxmlformats.org/'
                'drawingml/2006/wordprocessingDrawing">'
                f'<wp:extent cx="{cx}" cy="{cy}"/>'
                '<a:graphic xmlns:a="http://schemas.openxmlformats.org/'
                'drawingml/2006/main"><a:graphicData uri="http://schemas.'
                'openxmlformats.org/drawingml/2006/picture">'
                '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/'
                'drawingml/2006/picture"><pic:blipFill>'
                f'<a:blip r:embed="{rid}"/></pic:blipFill></pic:pic>'
                "</a:graphicData></a:graphic></wp:inline></w:drawing>"
                "</w:r></w:p>")
    # Trailing source pages with no text (an overflow line, a blank
    # last page) still get their page break.
    while doc.source_pages > current_page:
        parts.append("<w:p><w:pPr><w:pageBreakBefore/></w:pPr></w:p>")
        current_page += 1
    # Footer with Bangla page numbers when the source printed them.
    footer_part, footer_rel, footer_ref = "", "", ""
    if doc.has_page_numbers:
        footer_part = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:ftr xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:p><w:pPr>'
            '<w:jc w:val="center"/></w:pPr>'
            f'<w:r><w:rPr><w:rFonts w:ascii="{DIGITS_FONT}" '
            f'w:cs="{DIGITS_FONT}"/></w:rPr>'
            '<w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:rPr><w:rFonts w:ascii="{DIGITS_FONT}" '
            f'w:cs="{DIGITS_FONT}"/></w:rPr>'
            '<w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            f'<w:r><w:rPr><w:rFonts w:ascii="{DIGITS_FONT}" '
            f'w:cs="{DIGITS_FONT}"/></w:rPr>'
            '<w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:r><w:rPr><w:rFonts w:ascii="{DIGITS_FONT}" '
            f'w:cs="{DIGITS_FONT}"/></w:rPr><w:t>1</w:t></w:r>'
            f'<w:r><w:rPr><w:rFonts w:ascii="{DIGITS_FONT}" '
            f'w:cs="{DIGITS_FONT}"/></w:rPr>'
            '<w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>')
        footer_rel = ('<Relationship Id="rIdFooter1" Type="http://schemas.'
                      'openxmlformats.org/officeDocument/2006/relationships/'
                      'footer" Target="footer1.xml"/>')
        footer_ref = '<w:footerReference w:type="default" r:id="rIdFooter1"/>'
    sect = (f"<w:sectPr>{footer_ref}"
            f'<w:pgSz w:w="{int(doc.page_width * 20)}" '
            f'w:h="{int(doc.page_height * 20)}"/>'
            f'<w:pgMar w:left="{int(doc.margin_left * 20)}" '
            f'w:right="{int(doc.margin_right * 20)}" '
            f'w:top="{int(doc.margin_top * 20)}" '
            f'w:bottom="{int(doc.margin_bottom * 20)}"/></w:sectPr>')
    background = f'<w:background w:color="{doc.page_colour}"/>' \
        if doc.page_colour else ""
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/'
                '2006/relationships">' + background + "<w:body>" +
                "".join(parts) + sect + "</w:body></w:document>")
    overrides = ('<Override PartName="/word/document.xml" ContentType='
                 '"application/vnd.openxmlformats-officedocument.'
                 'wordprocessingml.document.main+xml"/>')
    if footer_part:
        overrides += ('<Override PartName="/word/footer1.xml" ContentType='
                      '"application/vnd.openxmlformats-officedocument.'
                      'wordprocessingml.footer+xml"/>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/'
                     'package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/'
                     'vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Default Extension="png" ContentType="image/png"/>'
                     '<Default Extension="jpeg" ContentType="image/jpeg"/>'
                     '<Default Extension="jpg" ContentType="image/jpeg"/>'
                     '<Default Extension="gif" ContentType="image/gif"/>'
                     + overrides + "</Types>")
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/'
                 'package/2006/relationships"><Relationship Id="rId1" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/'
                 '2006/relationships/officeDocument" '
                 'Target="word/document.xml"/></Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/'
                'package/2006/relationships">' + "".join(rels) +
                footer_rel + "</Relationships>")
    parts_dict = {
        "[Content_Types].xml": content_types.encode(),
        "_rels/.rels": root_rels.encode(),
        "word/document.xml": document.encode(),
        "word/_rels/document.xml.rels": doc_rels.encode(),
        "word/settings.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:settings xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:embedTrueTypeFonts/>'
            '<w:displayBackgroundShape/></w:settings>').encode(),
    }
    if footer_part:
        parts_dict["word/footer1.xml"] = footer_part.encode()
    parts_dict.update(image_parts)
    parts_dict = _embed_fonts_in_docx(parts_dict, font_dir)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts_dict.items():
            archive.writestr(name, data)


def _write_pdf(doc, path, font_dir, scale):
    try:
        import pymupdf
    except ImportError as error:
        raise RuntimeError(
            "PDF support needs PyMuPDF: pip install 'ansi2unicode[documents]'"
        ) from error
    regular, bold, _digits, _digits_bold = _find_fonts(font_dir)
    pdf = pymupdf.open()
    width, height = doc.page_width, doc.page_height
    left, right = doc.margin_left, width - doc.margin_right
    body = max(9.0, doc.body_size * scale)
    regular_font = (pymupdf.Font(fontfile=regular) if regular
                    else pymupdf.Font("helv"))
    bold_font = (pymupdf.Font(fontfile=bold or regular) if regular
                 else regular_font)
    state = {"page": None, "y": doc.margin_top, "number": 0}

    def new_page(number=None):
        state["number"] += 1
        page = pdf.new_page(width=width, height=height)
        state["page"] = page
        state["y"] = doc.margin_top
        if doc.page_colour:
            rgb = tuple(int(doc.page_colour[i:i + 2], 16) / 255
                        for i in (0, 2, 4))
            page.draw_rect(page.rect, color=rgb, fill=rgb)
        if regular:
            page.insert_font(fontname="bengali", fontfile=regular)
            page.insert_font(fontname="bengali-bold",
                             fontfile=bold or regular)
        if doc.has_page_numbers:
            label = _bn(number or state["number"])
            page.insert_text((width / 2 - 6, height - doc.margin_bottom / 2),
                             label, fontsize=body,
                             fontname="bengali" if regular else "helv")
        return page

    def ensure(space):
        if state["page"] is None or state["y"] + space > \
                height - doc.margin_bottom:
            new_page()

    def _line_height(font, size):
        natural = (font.ascender - font.descender) * size
        return max(size * 1.35, natural * 1.08)

    def _wrap_lines(text, font, size, max_width):
        lines = []
        for logical in text.splitlines():
            words = logical.split()
            if not words:
                lines.append("")
                continue
            current = ""
            for word in words:
                trial = (current + " " + word).strip()
                if (not current
                        or font.text_length(trial, size) <= max_width):
                    current = trial
                else:
                    lines.append(current)
                    current = word
            lines.append(current)
        return lines or [""]

    def draw_text(text, size, bold_run=False, align=0, indent=0.0,
                  space_before=0.0):
        if not text.strip():
            return
        state["y"] += space_before
        use_bold = bold_run and regular
        fontname = "bengali-bold" if use_bold else \
            "bengali" if regular else "helv"
        font = bold_font if use_bold else regular_font
        max_width = max(1.0, right - left - indent)
        lines = _wrap_lines(text, font, size, max_width)
        line_h = _line_height(font, size)
        ascender = font.ascender if font.ascender > 0 else 0.9
        for line in lines:
            if not line:
                state["y"] += line_h * 0.5
                continue
            if state["y"] + line_h > height - doc.margin_bottom:
                new_page()
            width = font.text_length(line, size)
            x = left + indent
            if align == 1:
                x += max(0.0, (max_width - width) / 2)
            elif align == 2:
                x += max(0.0, max_width - width)
            state["page"].insert_text(
                (x, state["y"] + ascender * size),
                line,
                fontsize=size,
                fontname=fontname,
            )
            state["y"] += line_h
        state["y"] += size * 0.35

    new_page()
    for block in doc.blocks:
        if block.kind == "pagebreak":
            new_page(number=None)
            continue
        if block.kind == "footnote":
            draw_text(f"{block.mark} " + block.text, body * 0.85,
                      space_before=body * 0.5)
        elif block.kind == "heading":
            size = body * (1.7 if block.level == 1 else 1.35)
            draw_text(block.text, size, bold_run=True, align=1,
                      space_before=body * 0.6)
        elif block.kind == "para":
            draw_text(block.text, body,
                      bold_run=bool(block.runs) and
                      all(r.bold for r in block.runs),
                      align=1 if block.align == "center" else 3,
                      indent=block.indent,
                      space_before=block.space_before)
        elif block.kind == "table" and block.cells:
            cols = max(sum(c.get("colspan", 1) for c in row)
                       for row in block.cells)
            col_w = (right - left) / max(1, cols)
            table_font_size = max(5.0, body * 0.9)
            measure_font = regular_font
            table_line_h = _line_height(measure_font, table_font_size)
            table_ascender = (measure_font.ascender
                              if measure_font.ascender > 0 else 0.9)
            table_fontname = "bengali" if regular else "helv"
            for row in block.cells:
                row_lines = []
                max_lines = 1
                for cell in row:
                    span = max(1, int(cell.get("colspan", 1)))
                    lines = _wrap_lines(
                        cell.get("text", ""),
                        measure_font,
                        table_font_size,
                        max(10.0, col_w * span - 8.0),
                    )
                    row_lines.append(lines)
                    max_lines = max(max_lines, len(lines))
                row_h = table_line_h * max_lines + 8.0
                ensure(row_h)
                x = left
                for cell, lines in zip(row, row_lines):
                    span = max(1, int(cell.get("colspan", 1)))
                    rect = pymupdf.Rect(x, state["y"], x + col_w * span,
                                        state["y"] + row_h)
                    if block.grid:
                        state["page"].draw_rect(rect)
                    if cell.get("text"):
                        for li, line in enumerate(lines):
                            if not line:
                                continue
                            baseline = (state["y"] + 4.0
                                        + table_ascender * table_font_size
                                        + li * table_line_h)
                            state["page"].insert_text(
                                (x + 4.0, baseline),
                                line,
                                fontsize=table_font_size,
                                fontname=table_fontname,
                            )
                    x += col_w * span
                state["y"] += row_h
            state["y"] += body * 0.4
        elif block.kind == "image":
            try:
                pix = pymupdf.Pixmap(block.image)
                img_w = right - left
                img_h = min(height * 0.6,
                            img_w * pix.height / max(1, pix.width))
                if block.bbox is not None:
                    img_w = block.bbox.x1 - block.bbox.x0
                    img_h = block.bbox.y1 - block.bbox.y0
                ensure(img_h + 12)
                x = left + max(0.0, (right - left - img_w) / 2)
                state["page"].insert_image(
                    pymupdf.Rect(x, state["y"], x + img_w,
                                 state["y"] + img_h),
                    stream=block.image)
                state["y"] += img_h + 12
            except Exception:
                pass
    pdf.set_metadata({"title": doc.title or "Document"})
    pdf.save(path)
    pdf.close()


# -------------------------------------------------------------------- API

def _output_stem(src, stem):
    stem = stem or Path(src).stem
    return stem if stem.endswith("_unicode") else stem + "_unicode"


def _convert(doc, src, out_dir, stem, formats, scale, font_dir, title,
             keep_latin=()):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_stem = _output_stem(src, stem)
    paths = {}
    for fmt in formats:
        path = out_dir / f"{out_stem}.{fmt}"
        if fmt == "md":
            _write_md(doc, path, out_stem.replace("_unicode", ""))
        elif fmt == "html":
            _write_html(doc, path, font_dir)
        elif fmt == "epub":
            _write_epub(doc, path, font_dir, title)
        elif fmt == "docx":
            if doc.source == "docx":
                _convert_docx_inplace(src, path, scale, font_dir, keep_latin)
            else:
                _write_docx(doc, path, font_dir, scale)
        elif fmt == "pdf":
            _write_pdf(doc, path, font_dir, scale)
        paths[fmt] = str(path)
    return paths


def convert_pdf(src, out_dir=".", *, stem=None, formats=("pdf",), scale=0.9,
                font_dir=None, title=None, keep_latin=()):
    """Convert an ANSI Bangla PDF to Unicode outputs. Returns
    {format: path}. PDF is written directly, no browser needed."""
    formats = _check_formats(formats, "pdf")
    doc = _read_pdf(src, keep_latin)
    return _convert(doc, src, out_dir, stem, formats, scale, font_dir,
                    title, keep_latin)


def convert_docx(src, out_dir=".", *, stem=None, formats=("docx",),
                 font_dir=None, scale=0.9, title=None, keep_latin=()):
    """Convert an ANSI Bangla .docx to Unicode outputs. Returns
    {format: path}. Already-Unicode input can be exported to
    pdf/epub/md/html; asking for docx then is an error."""
    formats = _check_formats(formats, "docx")
    parts = _docx_parts(src)
    if "docx" in formats and _is_already_unicode_docx(parts):
        raise ValueError(
            "document is already in Unicode; nothing to convert to .docx")
    doc = _read_docx(src, keep_latin, scale)
    return _convert(doc, src, out_dir, stem, formats, scale, font_dir,
                    title, keep_latin)


def convert_file(src, out_dir=".", formats=None, **kwargs):
    """Convert a PDF or .docx by extension. Returns {format: path}.
    Without formats, the output is the input's own format."""
    suffix = Path(src).suffix.lower()
    if suffix == ".pdf":
        return convert_pdf(src, out_dir,
                           formats=formats if formats is not None
                           else ("pdf",), **kwargs)
    if suffix == ".docx":
        return convert_docx(src, out_dir,
                            formats=formats if formats is not None
                            else ("docx",), **kwargs)
    raise ValueError(
        f"unsupported input type: {suffix or src} (use .pdf or .docx)")
