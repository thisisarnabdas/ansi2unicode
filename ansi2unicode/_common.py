# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading PDF spans, lines, pictures and measuring page layout."""

from __future__ import annotations

import os
import re
import statistics

from ._convert import convert_text

_BENGALI = re.compile(r"[\u0980-\u09ff]")


def is_mj(font):
    return "MJ" in (font or "")


def span_text(span):
    """Unicode text of one PDF span. Only MJ-font text is converted;
    other fonts pass through, except a danda typed as | after an
    English word still becomes ।."""
    text = span.get("text", "")
    if is_mj(span.get("font", "")):
        if _BENGALI.search(text):
            return text
        return convert_text(text)
    return text.replace("|", "\u0964")


def read_lines(page):
    """Text lines of a page as dicts: spans, x0, x1, base, size, mj_size."""
    lines = []
    data = page.get_text("dict")
    for block in data["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            spans = []
            for span in line["spans"]:
                if not span["text"]:
                    continue
                spans.append({
                    "font": span["font"], "text": span["text"],
                    "size": span["size"], "bbox": span["bbox"],
                    "origin": span["origin"], "flags": span["flags"],
                    "color": span.get("color", 0),
                })
            if not spans:
                continue
            lines.append({
                "spans": spans,
                "x0": min(s["bbox"][0] for s in spans),
                "x1": max(s["bbox"][2] for s in spans),
                "base": max(s["origin"][1] for s in spans),
                "size": max(s["size"] for s in spans),
                "mj_size": max((s["size"] for s in spans if is_mj(s["font"])),
                               default=0.0),
                "page": page.number,
            })
    lines.sort(key=lambda l: (round(l["base"], 1), l["x0"]))
    return lines


class Layout:
    """Measured page layout: body size, text edges, page size."""

    def __init__(self, doc, scale=0.9):
        self.scale = scale
        self.page_w = doc[0].rect.width if len(doc) else 595.0
        self.page_h = doc[0].rect.height if len(doc) else 842.0
        sizes, lefts, rights = [], [], []
        self.has_mj = False
        for page in doc:
            for line in read_lines(page):
                for span in line["spans"]:
                    if is_mj(span["font"]):
                        self.has_mj = True
                        if span["text"].strip():
                            sizes.append(span["size"])
                            lefts.append(span["bbox"][0])
                            rights.append(span["bbox"][2])
        self.body_size = statistics.median(sizes) if sizes else 12.0
        # Text edges: the commonest left/right among body-size lines.
        body_lefts = [l for l in lefts if l < self.page_w / 2]
        body_rights = [r for r in rights if r > self.page_w / 2]
        self.body_l = statistics.median(body_lefts) if body_lefts else 72.0
        self.body_r = statistics.median(body_rights) if body_rights else self.page_w - 72.0


def save_images(doc, page, page_no, out_dir, layout=None):
    """Save a page's pictures (soft mask applied) into out_dir.

    Returns [{'path', 'bbox', 'xref'}]. A picture stored with an /SMask
    keeps its transparency instead of coming out as a black square.
    """
    import pymupdf
    os.makedirs(out_dir, exist_ok=True)
    saved = []
    seen = set()
    for img in page.get_images(full=True):
        xref, smask = img[0], img[1]
        if xref in seen:
            continue
        seen.add(xref)
        try:
            pix = pymupdf.Pixmap(doc, xref)
            if pix.n - pix.alpha > 3:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            if smask:
                mask = pymupdf.Pixmap(doc, smask)
                if not pix.alpha:
                    pix = pymupdf.Pixmap(pix, 1)
                pix.set_alpha(mask.samples)
            rects = page.get_image_rects(xref)
            path = os.path.join(out_dir, f"p{page_no + 1}_img{xref}.png")
            pix.save(path)
            saved.append({"path": path, "xref": xref,
                          "bbox": rects[0] if rects else None})
        except Exception:
            continue
    return saved
