# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Document conversion: PDF / DOCX in, PDF / DOCX / ODT out.

Original clean-room implementation from the documented behaviour.
Word input defaults to OpenDocument Text (.odt) output and can still
be written back as Word. Word to Word is done in place, so styles,
spacing, alignment, page setup, tables, pictures, headers, footers and
footnotes stay as they were; only Classic ANSI runs change. PDF input
is measured (body size, text edges, page size, block positions,
tables, footnotes, page numbers) and rebuilt at that layout.
Bundled specialized Noto Serif Bengali W94 fonts (OFL) are
embedded by default; font_dir= or
ANSI2UNICODE_FONT_DIR overrides them.
"""

from __future__ import annotations

import glob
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

_FORMATS = ("pdf", "docx", "odt")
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
        if not fmt:
            continue
        if fmt not in _FORMATS:
            raise ValueError(f"unknown format: {fmt!r} (use {', '.join(_FORMATS)})")
        if fmt not in out:
            out.append(fmt)
    if not out:
        raise ValueError("no output format given (use pdf, docx or odt)")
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


def _read_docx(src, keep_latin, scale=0.9, *, parts=None):
    from . import docxrender
    if parts is None:
        parts = _docx_parts(src)
    if "word/document.xml" not in parts:
        raise ValueError("not a Word .docx file (no word/document.xml)")
    roots = {}
    if not _is_already_unicode_docx(parts):
        # Read the document as the in-place Word conversion would
        # write it (split runs merged, Classic ANSI runs converted and
        # scaled), so exporting the original and exporting the
        # converted .docx give the same ODT / PDF output.
        parts = _converted_parts(parts, scale, keep_latin, roots=roots)
    else:
        roots = None
    doc = Document(source="docx")
    with tempfile.TemporaryDirectory() as tmp:
        with keep_latin_words(keep_latin):
            model = docxrender.build_model(parts, tmp, roots=roots)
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


def _xml_equal(first, second):
    """Compare two small XML subtrees without serializing them."""
    if first is None or second is None:
        return first is second
    stack = [(first, second)]
    while stack:
        left, right = stack.pop()
        if (
            left.tag != right.tag
            or left.attrib != right.attrib
            or (left.text or "") != (right.text or "")
            or (left.tail or "") != (right.tail or "")
            or len(left) != len(right)
        ):
            return False
        if len(left):
            stack.extend(zip(left, right))
    return True


def _merge_runs(root):
    """Merge adjacent runs with identical formatting holding only text,
    so a word split by spell-check marks converts as one word. Word
    puts a proofErr element between such runs; those marks (and other
    zero-width markers between merged runs) are dropped."""
    tag_r = f"{_W}r"
    tag_rpr = f"{_W}rPr"
    tag_t = f"{_W}t"
    tag_text = (tag_rpr, tag_t)
    zero_width = _ZERO_WIDTH
    for parent in list(root.iter()):
        if len(parent) < 2:
            continue
        children = list(parent)
        index = 0
        changed = False
        while index < len(children) - 1:
            a = children[index]
            if a.tag != tag_r or any(c.tag not in tag_text for c in a):
                index += 1
                continue
            # Next run sibling, allowing zero-width markers between.
            nxt = index + 1
            while nxt < len(children) and children[nxt].tag in zero_width:
                nxt += 1
            if nxt >= len(children):
                break
            b = children[nxt]
            if b.tag != tag_r or any(c.tag not in tag_text for c in b):
                index += 1
                continue
            a_pr, b_pr = a.find(tag_rpr), b.find(tag_rpr)
            a_t, b_t = a.find(tag_t), b.find(tag_t)
            if a_t is not None and b_t is not None and _xml_equal(a_pr, b_pr):
                a_t.text = (a_t.text or "") + (b_t.text or "")
                del children[index + 1:nxt + 1]
                changed = True
                continue
            index += 1
        if changed:
            parent[:] = children


def _font_slots(rpr):
    """{ascii, hAnsi, cs, eastAsia} font names from an rPr, or {}."""
    if rpr is None:
        return {}
    fonts = rpr.find(f"{_W}rFonts")
    if fonts is None:
        return {}
    slots = {}
    for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
        value = fonts.get(f"{_W}{attr}")
        if value:
            slots[attr] = value
    return slots


def _run_font(run_el):
    rpr = run_el.find(f"{_W}rPr")
    if rpr is None:
        return ""
    fonts = rpr.find(f"{_W}rFonts")
    if fonts is None:
        return ""
    return fonts.get(f"{_W}ascii") or fonts.get(f"{_W}cs") or \
        fonts.get(f"{_W}hAnsi") or ""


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
                      styles_data=None, *, return_root=False):
    """Convert Classic ANSI runs in one WordprocessingML part in place.
    Returns (result, changed, page_field_was_mj), where result is the
    serialized bytes or, with return_root=True, the converted element."""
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

    tag_rpr = f"{_W}rPr"
    tag_t = f"{_W}t"
    xml_space = "{http://www.w3.org/XML/1998/namespace}space"

    def text_nodes(run_el):
        return [node for node in run_el.iter(tag_t)]

    def is_text_only(run_el, nodes=None):
        if nodes is None:
            nodes = text_nodes(run_el)
        if not nodes:
            return False
        for child in run_el:
            if child.tag != tag_rpr and child.tag != tag_t:
                return False
        return not _BENGALI.search(
            "".join(node.text or "" for node in nodes))

    with keep_latin_words(keep_latin):
        # Convert consecutive MJ runs as one text, so a pre-base vowel
        # sign or reph split from its consonant by a formatting change
        # still lands in logical order; the result is sliced back
        # across the runs at the old boundaries.
        grouped = set()

        def flush(group):
            raw = ["".join(clean(node.text) for node in nodes)
                   for _run_el, nodes in group]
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
            for (run_el, nodes), text in zip(group, pieces):
                nodes[0].text = text
                nodes[0].set(xml_space, "preserve")
                for node in nodes[1:]:
                    node.text = ""
                grouped.add(id(run_el))

        for parent in root.iter():
            group = []
            for child in parent:
                if child.tag in _ZERO_WIDTH and group:
                    continue
                if child.tag == f"{_W}r" and id(child) in mj_runs:
                    nodes = text_nodes(child)
                    if is_text_only(child, nodes):
                        group.append((child, nodes))
                        continue
                if group:
                    flush(group)
                    group = []
            if group:
                flush(group)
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
        return (None if return_root else data), False, page_field_was_mj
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
    if return_root:
        return root, True, page_field_was_mj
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


def _converted_parts(parts, scale, keep_latin, *, roots=None):
    """Word parts with every MJ run converted, as the in-place .docx
    conversion writes them (before fonts are embedded).

    When roots is a dict, converted XML roots needed by build_model are
    returned in it instead of being serialized only to be parsed again.
    """
    parts = dict(parts)
    styles_data = parts.get("word/styles.xml")
    model_parts = ("word/document.xml", "word/footnotes.xml",
                   "word/endnotes.xml")
    for name in list(parts):
        if re.match(r"word/(document|header\d*|footer\d*|footnotes|"
                    r"endnotes|comments)\.xml$", name):
            reuse = roots is not None and name in model_parts
            result, _changed, _mj = _convert_xml_part(
                parts[name], scale, keep_latin,
                is_header_footer=bool(re.match(r"word/(header|footer)",
                                               name)),
                styles_data=styles_data,
                return_root=reuse)
            if reuse:
                if result is not None:
                    roots[name] = result
            else:
                parts[name] = result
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


def _write_odt(doc, path, font_dir, scale, title):
    from .odtexport import write_odt

    regular, bold, digits, digits_bold = _find_fonts(font_dir)
    return write_odt(
        doc,
        path,
        scale=scale,
        title=title,
        fonts=(regular, bold, digits, digits_bold),
    )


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
        if fmt == "odt":
            _write_odt(doc, path, font_dir, scale, title)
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


def convert_docx(src, out_dir=".", *, stem=None, formats=("odt",),
                 font_dir=None, scale=0.9, title=None, keep_latin=()):
    """Convert an ANSI Bangla .docx to Unicode outputs. Returns
    {format: path}. ODT is the default output; pass formats=("docx",)
    to keep Word format. Already-Unicode input can be exported to
    odt/pdf; asking for docx then is an error."""
    formats = _check_formats(formats, "odt")
    parts = _docx_parts(src)
    if "docx" in formats and _is_already_unicode_docx(parts):
        raise ValueError(
            "document is already in Unicode; nothing to convert to .docx")
    doc = _read_docx(src, keep_latin, scale, parts=parts)
    return _convert(doc, src, out_dir, stem, formats, scale, font_dir,
                    title, keep_latin)


def convert_file(src, out_dir=".", formats=None, **kwargs):
    """Convert a PDF or .docx by extension. Returns {format: path}.
    Without formats, PDF stays PDF and Word documents become ODT."""
    suffix = Path(src).suffix.lower()
    if suffix == ".pdf":
        return convert_pdf(src, out_dir,
                           formats=formats if formats is not None
                           else ("pdf",), **kwargs)
    if suffix == ".docx":
        return convert_docx(src, out_dir,
                            formats=formats if formats is not None
                            else ("odt",), **kwargs)
    raise ValueError(
        f"unsupported input type: {suffix or src} (use .pdf or .docx)")
