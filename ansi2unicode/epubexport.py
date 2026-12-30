# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""EPUB 3 output helpers: stylesheet, opening/title pages, pictures."""

from __future__ import annotations

import html as html_mod
import os

from .blocks import is_letter_spaced, plain_line, unspace

EPUB_MAX_W = 1600
EPUB_MAX_H = 2560
TITLE_PAGE_GAP = 1.5

CSS = (
    "@font-face{font-family:'Noto Serif Bengali W94';src:url(fonts/regular.ttf)}"
    "@font-face{font-family:'Noto Serif Bengali W94';font-weight:bold;"
    "src:url(fonts/bold.ttf)}"
    "body{font-family:'Noto Serif Bengali W94',serif;line-height:1.6;"
    "text-align:justify}"
    "p{margin:0;text-indent:1.5em}"
    "p.first,h1,h2,h3{text-indent:0}"
    "h1,h2,h3{text-align:center;line-height:1.4}"
    "table{border-collapse:collapse;margin:1em auto}"
    "td{padding:.3em .6em;vertical-align:top}"
    "table.grid td{border:1px solid #888}"
    "img{max-width:100%}"
    "aside{font-size:.9em}"
)


def _line_text(line, spaced=False):
    text = plain_line(line)
    if spaced or is_letter_spaced(line):
        text = unspace(text)
    return text


def _opening_html(blocks, layout, title_page=False):
    """Heading blocks at a chapter/title opening as HTML.

    Letter-spaced headings are written as words. On a title page the
    large printed gaps are cut to TITLE_PAGE_GAP em so the lines fit
    one screen, and the largest line becomes the <h1>.
    """
    lines = []
    for block in blocks:
        for line in block.get("lines", []):
            lines.append((line, block.get("spaced", False)))
    if not lines:
        return ""
    biggest = max(line["size"] for line, _ in lines)
    parts = []
    prev_base = None
    for line, spaced in lines:
        text = html_mod.escape(_line_text(line, spaced))
        ratio = min(3.0, line["size"] / layout.body_size) \
            if layout.body_size else 1.0
        style = f"font-size:{ratio:.2f}em"
        if prev_base is not None:
            gap = (line["base"] - prev_base) / layout.body_size - 1.0
            gap = max(0.0, gap)
            if title_page:
                gap = min(gap, TITLE_PAGE_GAP)
            if gap > 0.05:
                style += f";margin-top:{gap:.2f}em"
        prev_base = line["base"]
        if title_page and line["size"] == biggest:
            parts.append(f'<h1 style="{style}">{text}</h1>')
        elif line["size"] > layout.body_size * 1.15:
            parts.append(f'<h2 style="{style}">{text}</h2>')
        else:
            parts.append(f'<p class="first" style="{style};text-align:center">'
                         f"{text}</p>")
    return "".join(parts)


def _web_image(path):
    """Picture bytes for the e-book: at most EPUB_MAX_W x EPUB_MAX_H,
    photographs as JPEG, diagrams (few colours) as PNG, transparency
    drawn on white. Returns (data, extension)."""
    import pymupdf
    pix = pymupdf.Pixmap(path)
    if pix.n - pix.alpha > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    had_alpha = bool(pix.alpha)
    if pix.alpha:
        white = pymupdf.Pixmap(pymupdf.csRGB, pix.irect, False)
        white.set_rect(white.irect, (255, 255, 255))
        # Composite: alpha-blend ink over white per pixel via samples.
        src, dst = pix.samples, bytearray(white.samples)
        n = pix.n
        for i in range(pix.width * pix.height):
            alpha = src[i * n + n - 1] / 255.0
            for c in range(3):
                dst[i * 3 + c] = int(src[i * n + c] * alpha +
                                     255 * (1 - alpha))
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix.width, pix.height,
                             bytes(dst), False)
    if pix.width > EPUB_MAX_W or pix.height > EPUB_MAX_H:
        scale = min(EPUB_MAX_W / pix.width, EPUB_MAX_H / pix.height)
        new_w, new_h = max(1, int(pix.width * scale)), \
            max(1, int(pix.height * scale))
        pix = pymupdf.Pixmap(pix, new_w, new_h)
    # Few colours -> diagram -> PNG; otherwise photograph -> JPEG.
    colours = set()
    samples = pix.samples
    step = max(1, (pix.width * pix.height) // 20000) * pix.n
    for i in range(0, len(samples) - pix.n + 1, step):
        colours.add(samples[i:i + 3])
        if len(colours) > 256:
            break
    original = os.path.getsize(path) if os.path.exists(path) else 0
    if len(colours) <= 256:
        data = pix.tobytes("png")
        if original and not had_alpha and len(data) > original and \
                pix.width * pix.height <= EPUB_MAX_W * EPUB_MAX_H:
            with open(path, "rb") as handle:
                return handle.read(), os.path.splitext(path)[1].lower() or ".png"
        return data, ".png"
    return pix.tobytes("jpeg", jpg_quality=82), ".jpg"
