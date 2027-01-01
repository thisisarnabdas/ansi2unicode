# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read WordprocessingML parts into a simple document block model.

build_model() reads WordprocessingML parts into blocks (paragraphs with
runs, tables with merged cells, pictures, page breaks, footnotes) used
by the ODT, PDF and Word exporters.
"""

from __future__ import annotations

import os
import re
import unicodedata
from xml.etree import ElementTree as ET

from ._convert import convert_text

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_BENGALI = re.compile(r"[ঀ-৿]")


def _w(tag):
    return f"{{{W}}}{tag}"


def _val(el, name="val"):
    return el.get(_w(name)) if el is not None else None


def _on(el):
    if el is None:
        return False
    value = _val(el)
    return value not in ("0", "false", "off", "none")


class _Styles:
    def __init__(self, parts):
        self.by_id = {}
        data = parts.get("word/styles.xml")
        if not data:
            return
        root = ET.fromstring(data)
        for style in root.findall(_w("style")):
            sid = style.get(_w("styleId"))
            if sid:
                self.by_id[sid] = style

    def chain(self, sid):
        seen, out = set(), []
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            style = self.by_id[sid]
            out.append(style)
            based = style.find(_w("basedOn"))
            sid = _val(based)
        return out

    def run_props(self, sid):
        props = {}
        for style in reversed(self.chain(sid)):
            rpr = style.find(_w("rPr"))
            if rpr is not None:
                props.update(_rpr_dict(rpr))
        return props

    def para_name(self, sid):
        for style in self.chain(sid):
            name = style.find(_w("name"))
            if name is not None:
                return _val(name) or ""
        return sid or ""


def _rpr_dict(rpr):
    props = {}
    fonts = rpr.find(_w("rFonts"))
    if fonts is not None:
        props["font"] = fonts.get(_w("ascii")) or fonts.get(_w("cs")) or \
            fonts.get(_w("hAnsi")) or ""
    if rpr.find(_w("b")) is not None or rpr.find(_w("bCs")) is not None:
        props["bold"] = _on(rpr.find(_w("b"))) or _on(rpr.find(_w("bCs")))
    if rpr.find(_w("i")) is not None or rpr.find(_w("iCs")) is not None:
        props["italic"] = _on(rpr.find(_w("i"))) or _on(rpr.find(_w("iCs")))
    sz = rpr.find(_w("sz"))
    if sz is None:
        sz = rpr.find(_w("szCs"))
    if sz is not None and _val(sz):
        props["size"] = int(_val(sz)) / 2
    vert = rpr.find(_w("vertAlign"))
    if vert is not None and _val(vert) in ("superscript", "subscript"):
        props["vert"] = _val(vert)
    color = rpr.find(_w("color"))
    if color is not None and _val(color) not in (None, "auto"):
        props["color"] = _val(color)
    if rpr.find(_w("u")) is not None:
        props["underline"] = _val(rpr.find(_w("u"))) != "none"
    return props


def _run_model(run_el, styles, any_mj, footnotes):
    rpr = run_el.find(_w("rPr"))
    props = {}
    if rpr is not None:
        style_el = rpr.find(_w("rStyle"))
        if style_el is not None:
            props.update(styles.run_props(_val(style_el)))
        props.update(_rpr_dict(rpr))
    font = props.get("font", "")
    # Latin font in MJ, or no Latin font and the cs font in MJ (the
    # font slot _rpr_dict reports is ascii, else cs, else hAnsi).
    fonts_el = rpr.find(_w("rFonts")) if rpr is not None else None
    slots = {attr: fonts_el.get(_w(attr)) for attr in
             ("ascii", "hAnsi", "cs") if fonts_el is not None
             and fonts_el.get(_w(attr))}
    latin = slots.get("ascii") or slots.get("hAnsi")
    if slots:
        is_mj = "MJ" in latin if latin else "MJ" in (slots.get("cs") or "")
    else:
        is_mj = "MJ" in font     # inherited through a style
    runs = []
    for node in run_el:
        if node.tag == _w("t"):
            text = node.text or ""
            if text:
                runs.append({"text": text, "bold": props.get("bold", False),
                             "italic": props.get("italic", False),
                             "size": props.get("size", 0.0),
                             "vert": props.get("vert"),
                             "color": props.get("color"),
                             "underline": props.get("underline", False),
                             "_mj": is_mj and not _BENGALI.search(text)})
        elif node.tag == _w("tab"):
            runs.append({"text": "\t", "vert": props.get("vert")})
        elif node.tag == _w("br"):
            if _val(node, "type") == "page":
                runs.append({"pagebreak": True})
            else:
                runs.append({"text": "\n", "vert": props.get("vert")})
        elif node.tag == _w("footnoteReference"):
            fid = node.get(_w("id"))
            runs.append({"note": fid, "text": "", "vert": "superscript"})
        elif node.tag == _w("endnoteReference"):
            runs.append({"note": "e" + str(node.get(_w("id"))), "text": "",
                         "vert": "superscript"})
    return runs


def _collect_runs(parent, runs, styles, any_mj, footnotes):
    """Collect visible runs, including tracked insertions and inline containers."""
    for child in parent:
        tag = child.tag
        if tag == _w("r"):
            runs.extend(_run_model(child, styles, any_mj, footnotes))
        elif tag == _w("sdt"):
            content = child.find(_w("sdtContent"))
            if content is not None:
                _collect_runs(content, runs, styles, any_mj, footnotes)
        elif tag in (
            _w("hyperlink"),
            _w("fldSimple"),
            _w("ins"),
            _w("moveTo"),
            _w("smartTag"),
            _w("customXml"),
            _w("dir"),
            _w("bdo"),
            _w("sdtContent"),
        ):
            _collect_runs(child, runs, styles, any_mj, footnotes)


def _para_model(p_el, styles, any_mj, footnotes, rels, parts, tmp_dir,
                images):
    ppr = p_el.find(_w("pPr"))
    style_id, align, page_break_before = "", "", False
    spacing_before = spacing_after = 0.0
    first_indent = left_indent = 0.0
    if ppr is not None:
        style_id = _val(ppr.find(_w("pStyle"))) or ""
        align = _val(ppr.find(_w("jc"))) or ""
        page_break_before = ppr.find(_w("pageBreakBefore")) is not None
        spacing = ppr.find(_w("spacing"))
        if spacing is not None:
            spacing_before = int(spacing.get(_w("before"), 0)) / 20
            spacing_after = int(spacing.get(_w("after"), 0)) / 20
        ind = ppr.find(_w("ind"))
        if ind is not None:
            first_indent = int(ind.get(_w("firstLine"), 0)) / 20
            left_indent = int(ind.get(_w("left"), 0)) / 20
    name = styles.para_name(style_id)
    runs = []
    _collect_runs(p_el, runs, styles, any_mj, footnotes)
    # Convert consecutive MJ runs as one text, so a word split across
    # runs (spell-check marks, a formatting change) keeps its pre-base
    # vowel signs and reph in logical order; slice back at the old
    # boundaries. (Documents read through convert_docx arrive already
    # converted; this covers build_model used on its own.)
    index = 0
    while index < len(runs):
        if not runs[index].get("_mj"):
            index += 1
            continue
        end = index
        while end < len(runs) and runs[end].get("_mj"):
            end += 1
        group = runs[index:end]
        raw = [run["text"].replace("\u200d", "").replace("\u200c", "")
               for run in group]
        whole = convert_text("".join(raw))
        pieces = [whole] if len(raw) == 1 else \
            [convert_text(text) for text in raw]
        if whole != "".join(pieces):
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
        for run, text in zip(group, pieces):
            run["text"] = text
        index = end
    for run in runs:
        run.pop("_mj", None)
    runs = [run for run in runs if run.get("text") or run.get("note")
            or run.get("pagebreak")]
    # Pictures (DrawingML blips and VML imagedata).
    pictures = []
    for blip in p_el.iter(f"{{{A}}}blip"):
        target = rels.get(blip.get(f"{{{R}}}embed"), "")
        part = target if target.startswith("word/") else "word/" + target.lstrip("/")
        if part in parts:
            path = os.path.join(tmp_dir, os.path.basename(part))
            with open(path, "wb") as handle:
                handle.write(parts[part])
            pictures.append(path)
            images.append(path)
    for imagedata in p_el.iter(
            "{urn:schemas-microsoft-com:vml}imagedata"):
        target = rels.get(imagedata.get(f"{{{R}}}id"), "")
        part = target if target.startswith("word/") else "word/" + target.lstrip("/")
        if part in parts:
            path = os.path.join(tmp_dir, os.path.basename(part))
            with open(path, "wb") as handle:
                handle.write(parts[part])
            pictures.append(path)
            images.append(path)
    level = 0
    match = re.search(r"[Hh]eading\s*(\d)", name) or \
        re.search(r"[Hh]eading\s*(\d)", style_id)
    if match:
        level = int(match.group(1))
    elif name.lower() == "title" or style_id.lower() == "title":
        level = 1
    return {"kind": "p", "runs": runs, "level": level, "align": align,
            "style": name, "page_break_before": page_break_before,
            "space_before": spacing_before, "space_after": spacing_after,
            "first_indent": first_indent, "left_indent": left_indent,
            "pictures": pictures}


def _table_model(tbl_el, styles, any_mj, footnotes, rels, parts, tmp_dir,
                 images):
    tblpr = tbl_el.find(_w("tblPr"))
    grid = False
    if tblpr is not None:
        style_el = tblpr.find(_w("tblStyle"))
        if style_el is not None and "grid" in (_val(style_el) or "").lower():
            grid = True
        borders = tblpr.find(_w("tblBorders"))
        if borders is not None:
            for edge in borders:
                if _val(edge) not in (None, "nil", "none"):
                    grid = True
    rows = []
    # Track vertical merges: column -> (cell, remaining rows unknown)
    open_merges = {}
    for tr in tbl_el.findall(_w("tr")):
        row, col = [], 0
        for tc in tr.findall(_w("tc")):
            tcpr = tc.find(_w("tcPr"))
            colspan, vmerge = 1, None
            if tcpr is not None:
                span = tcpr.find(_w("gridSpan"))
                if span is not None:
                    colspan = int(_val(span) or 1)
                vm = tcpr.find(_w("vMerge"))
                if vm is not None:
                    vmerge = _val(vm) or "continue"
            if vmerge == "continue":
                if col in open_merges:
                    open_merges[col]["rowspan"] = \
                        open_merges[col].get("rowspan", 1) + 1
                col += colspan
                continue
            blocks = [_para_model(p, styles, any_mj, footnotes, rels, parts,
                                  tmp_dir, images)
                      for p in tc.findall(_w("p"))]
            cell = {"blocks": blocks, "colspan": colspan, "rowspan": 1}
            if vmerge == "restart":
                open_merges[col] = cell
            row.append(cell)
            col += colspan
        rows.append(row)
    return {"kind": "table", "rows": rows, "grid": grid}


def build_model(parts, tmp_dir):
    """Word parts {name: bytes} -> {'blocks', 'footnotes', 'images',
    'page_width', 'page_height', 'margins', 'title'}."""
    os.makedirs(tmp_dir, exist_ok=True)
    styles = _Styles(parts)
    rels = {}
    rel_data = parts.get("word/_rels/document.xml.rels")
    if rel_data:
        for rel in ET.fromstring(rel_data):
            rels[rel.get("Id")] = rel.get("Target", "")
    footnotes = {}
    for part_name, prefix in (("word/footnotes.xml", ""),
                              ("word/endnotes.xml", "e")):
        data = parts.get(part_name)
        if not data:
            continue
        root = ET.fromstring(data)
        tag = "footnote" if not prefix else "endnote"
        for note in root.findall(_w(tag)):
            nid = note.get(_w("id"))
            if nid is None or _val(note, "type") in ("separator",
                                                     "continuationSeparator"):
                continue
            paras = [_para_model(p, styles, True, footnotes, rels, parts,
                                 tmp_dir, [])
                     for p in note.findall(_w("p"))]
            footnotes[prefix + str(nid)] = paras
    root = ET.fromstring(parts["word/document.xml"])
    any_mj = b"SutonnyMJ" in parts["word/document.xml"]
    body = root.find(_w("body"))
    blocks, images = [], []
    page_w, page_h = 595.0, 842.0
    margins = {"left": 72.0, "right": 72.0, "top": 72.0, "bottom": 72.0}
    sect = root.find(f".//{_w('sectPr')}")
    if sect is not None:
        size = sect.find(_w("pgSz"))
        if size is not None:
            page_w = int(size.get(_w("w"), 11906)) / 20
            page_h = int(size.get(_w("h"), 16838)) / 20
        mar = sect.find(_w("pgMar"))
        if mar is not None:
            for side in margins:
                if mar.get(_w(side)):
                    margins[side] = int(mar.get(_w(side))) / 20
    for child in body:
        if child.tag == _w("p"):
            para = _para_model(child, styles, any_mj, footnotes, rels,
                               parts, tmp_dir, images)
            if para["page_break_before"]:
                blocks.append({"kind": "pagebreak"})
            # Split at inline page breaks.
            segment = []
            for run in para["runs"]:
                if run.get("pagebreak"):
                    blocks.append({**para, "runs": segment})
                    blocks.append({"kind": "pagebreak"})
                    segment = []
                else:
                    segment.append(run)
            blocks.append({**para, "runs": segment})
        elif child.tag == _w("tbl"):
            blocks.append(_table_model(child, styles, any_mj, footnotes,
                                       rels, parts, tmp_dir, images))
    return {"blocks": blocks, "footnotes": footnotes, "images": images,
            "page_width": page_w, "page_height": page_h,
            "margins": margins}


def _paragraphs(blocks):
    for block in blocks:
        if block.get("kind") == "p":
            yield block
        elif block.get("kind") == "table":
            for row in block["rows"]:
                for cell in row:
                    yield from _paragraphs(cell["blocks"])


def para_text(para):
    return "".join(r.get("text", "") for r in para["runs"])


def _body_size(model):
    sizes = [r["size"] for p in _paragraphs(model["blocks"])
             for r in p["runs"] if r.get("size")]
    if not sizes:
        return 11.0
    sizes.sort()
    return sizes[len(sizes) // 2]

