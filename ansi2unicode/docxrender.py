# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Render a converted Word document as EPUB / HTML / Markdown / PDF.

build_model() reads WordprocessingML parts into a simple block model
(paragraphs with runs, tables with merged cells, pictures, page
breaks, footnotes); the exporters write that model out.
"""

from __future__ import annotations

import html as html_mod
import os
import re
import unicodedata
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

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


def _runs_html(runs, link):
    """Runs as HTML spans; link(note_id) -> href for footnote marks."""
    out = []
    for run in runs:
        if run.get("note") is not None and not run.get("text"):
            nid = run["note"]
            out.append(f'<a epub:type="noteref" id="fnref{nid}" '
                       f'href="{link(nid)}"><sup>{nid}</sup></a>')
            continue
        text = html_mod.escape(run.get("text", ""))
        style = ""
        if run.get("size"):
            style += f"font-size:{run['size']:.1f}pt;"
        if run.get("bold"):
            style += "font-weight:bold;"
        if run.get("italic"):
            style += "font-style:italic;"
        if run.get("color"):
            style += f"color:#{run['color']};"
        span = f'<span style="{style}">{text}</span>' if style else \
            f"<span>{text}</span>"
        if run.get("vert") == "superscript":
            span = f"<sup>{span}</sup>"
        elif run.get("vert") == "subscript":
            span = f"<sub>{span}</sub>"
        out.append(span)
    return "".join(out)


def _md_runs(runs, _unused=False):
    out = []
    for run in runs:
        text = run.get("text", "")
        if run.get("vert") == "superscript" and text:
            text = f"<sup>{text}</sup>"
        elif run.get("vert") == "subscript" and text:
            text = f"<sub>{text}</sub>"
        elif run.get("bold") and run.get("italic"):
            text = f"***{text}***"
        elif run.get("bold"):
            text = f"**{text}**"
        elif run.get("italic"):
            text = f"*{text}*"
        out.append(text)
    return "".join(out)


def _table_html(block, render_blocks):
    opening = '<table class="grid">' if block.get("grid") else "<table>"
    rows = []
    for row in block["rows"]:
        cells = []
        for cell in row:
            attrs = ""
            if cell.get("colspan", 1) > 1:
                attrs += f' colspan="{cell["colspan"]}"'
            if cell.get("rowspan", 1) > 1:
                attrs += f' rowspan="{cell["rowspan"]}"'
            cells.append(f"<td{attrs}>{render_blocks(cell['blocks'])}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return opening + "".join(rows) + "</table>"


# ------------------------------------------------------------------ EPUB

def _body_size(model):
    sizes = [r["size"] for p in _paragraphs(model["blocks"])
             for r in p["runs"] if r.get("size")]
    if not sizes:
        return 11.0
    sizes.sort()
    return sizes[len(sizes) // 2]


def _chapters(model):
    """Split blocks into chapters.

    With page breaks: each break starts a page/chapter titled by the
    large lines it opens with. Without: large bold headings start
    chapters. Returns [(title, blocks, [(section_title, anchor)])].
    """
    blocks = model["blocks"]
    body = _body_size(model)
    has_breaks = any(b.get("kind") == "pagebreak" for b in blocks)
    groups, current = [], []
    for block in blocks:
        if block.get("kind") == "pagebreak":
            if has_breaks:
                groups.append(current)
                current = []
            continue
        if not has_breaks and block.get("kind") == "p" and current:
            text = para_text(block).strip()
            size = max((r.get("size", 0) for r in block["runs"]), default=0)
            bold = any(r.get("bold") for r in block["runs"])
            if text and size >= body * 1.4 and (bold or block.get("level")):
                groups.append(current)
                current = []
        current.append(block)
    groups.append(current)
    chapters = []
    for group in groups:
        # Title: opening large lines (first up-to-3 non-empty paras
        # larger than body), joined with ': '.
        title_parts, sections = [], []  # (text, size)
        seen_text = 0
        for block in group:
            if block.get("kind") != "p":
                continue
            text = para_text(block).strip()
            if not text:
                continue
            size = max((r.get("size", 0) for r in block["runs"]), default=0)
            bold = any(r.get("bold") for r in block["runs"])
            if seen_text < 3 and size > body * 1.05:
                title_parts.append((text, size))
            elif bold and size <= body * 1.05 and len(text) <= 80:
                sections.append(text)
            seen_text += 1
            if seen_text >= 3 and title_parts:
                pass
        if title_parts:
            biggest = max(title_parts, key=lambda part: part[1])
            others = [s for _t, s in title_parts if _t != biggest[0]]
            if others and biggest[1] >= max(others) * 1.4:
                title = biggest[0]
            else:
                title = ": ".join(text for text, _s in title_parts[:2])
        else:
            title = ""
        chapters.append((title, group, sections))
    return chapters


def export_epub(model, path, font_dir, title=None):
    """Write the model as a reflowable EPUB 3 book. Returns path."""
    from .epubexport import CSS, _web_image
    body = _body_size(model)
    chapters = _chapters(model)
    # Book title: largest line of the opening chapter, else given/first.
    book_title = title
    if not book_title and chapters:
        best, best_size = "", 0
        for block in chapters[0][1]:
            if block.get("kind") == "p":
                size = max((r.get("size", 0) for r in block["runs"]),
                           default=0)
                if size > best_size and para_text(block).strip():
                    best, best_size = para_text(block).strip(), size
        book_title = best or "Document"
    files, manifest, spine, nav = {}, [], [], []
    image_files = {}

    def image_ref(src_path):
        if src_path in image_files:
            return image_files[src_path]
        try:
            data, ext = _web_image(src_path)
        except Exception:
            with open(src_path, "rb") as handle:
                data = handle.read()
            ext = os.path.splitext(src_path)[1].lower() or ".png"
        name = f"images/image{len(image_files) + 1}{ext}"
        files[f"OEBPS/{name}"] = data
        media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                 ".png": "image/png", ".gif": "image/gif"}.get(
                     ext, "image/png")
        manifest.append(f'<item id="img{len(image_files) + 1}" href="{name}" '
                        f'media-type="{media}"/>')
        image_files[src_path] = "../" + name
        return image_files[src_path]

    footnotes = model.get("footnotes", {})
    for index, (ch_title, group, sections) in enumerate(chapters, 1):
        notes_used = []
        parts = []
        empty_run = 0
        first = True

        def render_para(block, margin_em):
            text = para_text(block)
            size = max((r.get("size", 0) for r in block["runs"]), default=0)
            bold = any(r.get("bold") for r in block["runs"])
            style = ""
            if margin_em:
                style += f"margin-top:{margin_em:.2f}em;"
            if block.get("align") == "center":
                style += "text-align:center;"
            inner = _runs_html(block["runs"],
                               lambda nid: f"#fn{nid}")
            for run in block["runs"]:
                if run.get("note") is not None and \
                        run["note"] not in notes_used:
                    notes_used.append(run["note"])
            pictures = "".join(
                f'<img src="{image_ref(p)}" alt=""/>'
                for p in block.get("pictures", []))
            if size > body * 1.05 and text.strip():
                tag = "h1" if size >= body * 1.5 else "h2"
                return f'<{tag} style="{style}">{inner}</{tag}>{pictures}'
            if bold and size <= body * 1.05 and 0 < len(text.strip()) <= 80 \
                    and text.strip() in sections:
                nonlocal_section[0] += 1
                return (f'<h2 id="sec{nonlocal_section[0]}" style="{style}">'
                        f"{inner}</h2>{pictures}")
            cls = ' class="first"' if first else ""
            return f'<p{cls} style="{style}">{inner}</p>{pictures}'

        nonlocal_section = [0]
        for block in group:
            if block.get("kind") == "table":
                margin = min(empty_run, 2) * 1.6 if not first else 0
                empty_run = 0
                style = f' style="margin-top:{margin:.2f}em"' if margin else ""
                html = _table_html(
                    block,
                    lambda blocks: "".join(
                        render_para(b, 0) for b in blocks
                        if b.get("kind") == "p"))
                parts.append(html.replace("<table", f"<table{style}", 1)
                             if style else html)
                first = False
                continue
            if block.get("kind") != "p":
                continue
            if not para_text(block).strip() and not block.get("pictures"):
                empty_run += 1
                continue
            margin = 0 if first else min(empty_run, 2) * 1.6
            empty_run = 0
            parts.append(render_para(block, margin))
            first = False
        # Footnotes gathered at chapter end as pop-up asides.
        for nid in notes_used:
            paras = footnotes.get(str(nid), [])
            inner = "".join(
                f"<p>{_runs_html(p['runs'], lambda n: f'#fn{n}')}</p>"
                for p in paras)
            parts.append(
                f'<aside epub:type="footnote" id="fn{nid}">'
                f'<a href="#fnref{nid}">↩</a>{inner}</aside>')
        heading = ch_title or book_title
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
        if ch_title or index == 1:
            nav.append(f'<li><a href="text/chapter{index}.xhtml">'
                       f"{xml_escape(ch_title or book_title)}</a>")
            if sections:
                nav.append("<ol>" + "".join(
                    f'<li><a href="text/chapter{index}.xhtml#sec{i + 1}">'
                    f"{xml_escape(s)}</a></li>"
                    for i, s in enumerate(sections)) + "</ol>")
            nav.append("</li>")
    # Fonts.
    for name, fnames in (("regular", ("NotoSerifBengaliW94-Regular.ttf",
                                      "NotoSerifBengali-Regular.ttf")),
                         ("bold", ("NotoSerifBengaliW94-Bold.ttf",
                                   "NotoSerifBengali-Bold.ttf"))):
        fpath = ""
        if font_dir:
            for fname in fnames:
                candidate = os.path.join(font_dir, fname)
                if os.path.exists(candidate):
                    fpath = candidate
                    break
        if fpath and os.path.exists(fpath):
            with open(fpath, "rb") as handle:
                files[f"OEBPS/fonts/{name}.ttf"] = handle.read()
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
        f"<title>{xml_escape(book_title)}</title></head><body>"
        f'<nav epub:type="toc"><ol>{"".join(nav)}</ol></nav>'
        "</body></html>").encode()
    import uuid
    files["OEBPS/content.opf"] = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="bookid"><metadata '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="bookid">urn:uuid:{uuid.uuid4()}</dc:identifier>'
        f"<dc:title>{xml_escape(book_title)}</dc:title>"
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
    return path
