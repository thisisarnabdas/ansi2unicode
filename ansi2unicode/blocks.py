# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading order as blocks (paragraphs, headings, pictures, tables,
footnotes) from PDF pages, for MD, DOCX and EPUB output."""

from __future__ import annotations

import re

from ._common import read_lines, save_images, span_text

_BN_DIGITS = "০১২৩৪৫৬৭৮৯"


def _bn_number(text):
    return "".join(_BN_DIGITS[int(c)] if c.isdigit() else c for c in text)


def plain_line(line):
    """Converted plain text of a line dict."""
    return "".join(span_text(s) for s in line["spans"]).strip()


def is_letter_spaced(line):
    """A heading set letter by letter: single letters separated by
    spaces (double space between words)."""
    text = plain_line(line)
    tokens = text.split(" ")
    singles = [t for t in tokens if len(t) == 1]
    return len(tokens) >= 3 and len(singles) >= max(3, len(tokens) - 1)


def unspace(text):
    """'প্র থ ম  প র্ব' -> 'প্রথম পর্ব' (double space = word break)."""
    return " ".join(part.replace(" ", "") for part in text.split("  ")).strip()


# ---------------------------------------------------------------- tables

def _horizontal_rules(page):
    """Long horizontal rules: drawn lines and thin filled rectangles.
    A table border is drawn as one segment per cell, so collinear
    segments at the same height are joined into a single rule."""
    segments = []
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if rect.width > 20 and rect.height < 2.5:
            segments.append((rect.y0, rect.x0, rect.x1))
        for item in drawing["items"]:
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) < 1 and abs(p1.x - p2.x) > 20:
                    segments.append((p1.y, min(p1.x, p2.x),
                                     max(p1.x, p2.x)))
    segments.sort()
    rules = []
    for y, x0, x1 in segments:
        if rules and abs(y - rules[-1][0]) < 2 and x0 <= rules[-1][2] + 4:
            rules[-1] = (rules[-1][0], min(rules[-1][1], x0),
                         max(rules[-1][2], x1))
        else:
            rules.append((y, x0, x1))
    # A joined rule is only a rule if it spans a real width; a lone
    # short segment (an underline) is not.
    return [rule for rule in rules if rule[2] - rule[1] > 80]


def _vertical_rules(page):
    """Vertical rules, with the per-row segments of a table border
    joined into one rule spanning the table's height."""
    segments = []
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        if rect.height > 15 and rect.width < 2.5:
            segments.append((rect.x0, rect.y0, rect.y1))
        for item in drawing["items"]:
            if item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.x - p2.x) < 1 and abs(p1.y - p2.y) > 15:
                    segments.append((p1.x, min(p1.y, p2.y),
                                     max(p1.y, p2.y)))
    segments.sort()
    rules = []
    for x, y0, y1 in segments:
        if rules and abs(x - rules[-1][0]) < 2 and y0 <= rules[-1][2] + 4:
            rules[-1] = (rules[-1][0], min(rules[-1][1], y0),
                         max(rules[-1][2], y1))
        else:
            rules.append((x, y0, y1))
    return [rule for rule in rules if rule[2] - rule[1] > 30]


def find_tables(page, layout):
    """Tables on a page: ruled all round (grid of drawn lines, merged
    cells included via PyMuPDF fallback) and horizontal-rules-only
    stacks. A single rule is not a table."""
    import pymupdf
    tables = []
    hrules = _horizontal_rules(page)
    vrules = _vertical_rules(page)
    # Ruled grid: >=3 horizontal and >=3 vertical rules sharing a span.
    used_h = set()
    if len(vrules) >= 3:
        xs = [v[0] for v in vrules]
        top = min(v[1] for v in vrules)
        bottom = max(v[2] for v in vrules)
        grid_h = [h for h in hrules
                  if h[1] <= xs[0] + 4 and h[2] >= xs[-1] - 4
                  and top - 4 <= h[0] <= bottom + 4]
        if len(grid_h) >= 3:
            ys = [h[0] for h in grid_h]
            cells = []
            for r in range(len(ys) - 1):
                for c in range(len(xs) - 1):
                    cells.append((xs[c], ys[r], xs[c + 1], ys[r + 1]))
            tables.append({
                "bbox": pymupdf.Rect(xs[0], ys[0], xs[-1], ys[-1]),
                "ruled": True,
                "rows": [[""] * (len(xs) - 1) for _ in range(len(ys) - 1)],
                "cells": cells})
            used_h = {id(h) for h in grid_h}
    if not tables:
        try:
            for table in page.find_tables().tables:
                if len([v for v in vrules
                        if table.bbox[0] - 6 <= v[0] <= table.bbox[2] + 6]) < 2:
                    continue
                rows = table.extract()
                # Drop spurious narrow empty columns.
                keep = [c for c in range(table.col_count)
                        if any((rows[r][c] or "").strip()
                               for r in range(len(rows)))]
                if len(rows) >= 2 and len(keep) >= 2:
                    cells = []
                    for r in range(len(rows)):
                        for c in keep:
                            cells.append(table.cells[r * table.col_count + c])
                    tables.append({"bbox": pymupdf.Rect(table.bbox),
                                   "ruled": True,
                                   "rows": [[rows[r][c] for c in keep]
                                            for r in range(len(rows))],
                                   "cells": cells})
        except Exception:
            pass
    rules = [h for h in hrules if id(h) not in used_h]
    stacks, current = [], []
    for rule in rules:
        if current and (abs(rule[1] - current[0][1]) > 6 or
                        abs(rule[2] - current[0][2]) > 6 or
                        rule[0] - current[-1][0] > 80):
            stacks.append(current)
            current = []
        current.append(rule)
    if current:
        stacks.append(current)
    for stack in stacks:
        if len(stack) < 3:
            continue
        bbox = pymupdf.Rect(stack[0][1], stack[0][0], stack[0][2], stack[-1][0])
        if any(bbox.intersects(t["bbox"]) for t in tables):
            continue
        inside = [l for l in read_lines(page)
                  if bbox.y0 < l["base"] < bbox.y1 + 4]
        if len(inside) < 2:
            continue
        tables.append({"bbox": bbox, "ruled": False,
                       "rules": [r[0] for r in stack]})
    tables.sort(key=lambda t: t["bbox"].y0)
    return tables


def _table_block(page, page_no, table):
    """Table as {'kind':'table','rows':[[{'lines':[line,...]},...],...]}."""
    lines = read_lines(page)
    if table.get("ruled") and table.get("cells"):
        # cells: flat list of cell rects or None, row-major.
        ncols = max(len(r) for r in table["rows"])
        rows = []
        cells = table["cells"]
        for r in range(len(table["rows"])):
            row = []
            for c in range(ncols):
                rect = cells[r * ncols + c] if r * ncols + c < len(cells) else None
                cell_lines = []
                if rect is not None:
                    for line in lines:
                        if rect[0] - 1 <= line["x0"] < rect[2] and \
                                rect[1] - 1 <= line["base"] <= rect[3] + 2:
                            cell_lines.append(line)
                row.append({"lines": cell_lines})
            rows.append(row)
        return {"kind": "table", "rows": rows, "ruled": True,
                "bbox": table["bbox"], "page": page_no}
    rules = table["rules"]
    row_lines = []
    for top, bottom in zip(rules, rules[1:]):
        row_lines.append([l for l in lines if top < l["base"] <= bottom + 2])
    # Columns from where text starts across rows.
    starts = sorted({round(l["x0"]) for row in row_lines for l in row})
    columns = []
    for start in starts:
        if not columns or start - columns[-1] > 24:
            columns.append(start)
    if len(columns) < 2:
        columns = [table["bbox"].x0]
    rows = []
    for row in row_lines:
        cells = [{"lines": []} for _ in columns]
        for line in row:
            index = max(i for i, x in enumerate(columns) if line["x0"] >= x - 6)
            cells[index]["lines"].append(line)
        rows.append(cells)
    return {"kind": "table", "rows": rows, "ruled": False,
            "bbox": table["bbox"], "page": page_no}


# ------------------------------------------------------------- footnotes

def _mark_superscripts(lines):
    """Flag small raised spans as superscript note marks."""
    for line in lines:
        body = line.get("size", 0)
        for span in line["spans"]:
            origin = span.get("origin", (0, line.get("base", 0)))
            rise = line.get("base", origin[1]) - origin[1]
            if span["size"] < body * 0.85 and rise > body * 0.15:
                span["sup"] = True
    return lines


def _footnote_mark(line, layout, lowest_body_base, lines):
    """Footnote mark ('*', '২', ...) if this line starts a footnote:
    smaller than body, below the body text, starting with a mark.
    A number counts only with a matching raised number above."""
    if line.get("size", 0) >= layout.body_size * 0.95:
        return None
    if line.get("base", 0) <= lowest_body_base:
        return None
    text = plain_line(line)
    match = re.match(r"^([*†‡§])\s", text)
    if match:
        return match.group(1)
    match = re.match(r"^([0-9০-৯]+)[.)]?\s", text)
    if not match:
        return None
    number = _bn_number(match.group(1))
    # Matching raised mark in the body lines above.
    for other in lines:
        if other is line or other.get("base", 0) > lowest_body_base:
            continue
        for span in other["spans"]:
            if span.get("sup") and _bn_number(span_text(span).strip()) == number:
                return number
    return None


def _link_mark(lines, mark, note_id, lowest_body_base):
    """Link the raised mark in body text to footnote note_id."""
    for line in lines:
        if line.get("base", 0) > lowest_body_base:
            continue
        for span in line["spans"]:
            if span.get("sup") and _bn_number(span_text(span).strip()) == mark:
                span["note"] = note_id
                return True
    return False


# ---------------------------------------------------------------- blocks

def read_blocks(doc, layout, tmp_dir):
    """Whole PDF as blocks in reading order.

    Block kinds: 'p' paragraph, 'h' heading, 'table', 'image',
    'pagebreak', 'footnote'. Paragraph blocks carry lines, page,
    numbered/hang for reference lists, and y positions for layout.
    """
    blocks = []
    note_id = 0
    for page in doc:
        page_no = page.number
        tables = find_tables(page, layout)
        table_blocks = {id(t): _table_block(page, page_no, t) for t in tables}
        lines = _mark_superscripts(read_lines(page))
        # Page number: a digits-only line near top/bottom edge.
        page_number = None
        for line in lines:
            text = plain_line(line)
            if re.fullmatch(r"[০-৯0-9]+", text) and \
                    (line["base"] < 70 or line["base"] > layout.page_h - 70):
                page_number = _bn_number(text)
                line["page_number"] = True
        body_lines = [l for l in lines if not l.get("page_number")
                      and l["size"] >= layout.body_size * 0.95]
        lowest = max((l["base"] for l in body_lines), default=0)
        emitted_tables = set()
        current = None

        def flush():
            nonlocal current
            if current is not None:
                blocks.append(current)
                current = None

        images = []
        try:
            images = save_images(doc, page, page_no, tmp_dir, layout)
        except Exception:
            images = []
        items = []
        for line in lines:
            if line.get("page_number"):
                continue
            items.append((line["base"], "line", line))
        for table in tables:
            items.append((table["bbox"].y0 + 1, "table", table))
        for image in images:
            y = image["bbox"].y0 if image.get("bbox") else 0
            items.append((y, "image", image))
        items.sort(key=lambda item: item[0])

        for _y, kind, obj in items:
            if kind == "table":
                if id(obj) in emitted_tables:
                    continue
                emitted_tables.add(id(obj))
                flush()
                block = table_blocks[id(obj)]
                block["y"] = obj["bbox"].y0
                blocks.append(block)
                continue
            if kind == "image":
                flush()
                blocks.append({"kind": "image", "path": obj["path"],
                               "bbox": obj.get("bbox"), "page": page_no,
                               "y": _y})
                continue
            line = obj
            if any(t["bbox"].x0 - 1 <= line["x0"] <= t["bbox"].x1 and
                   t["bbox"].y0 - 1 <= line["base"] <= t["bbox"].y1 + 1
                   for t in tables):
                continue
            mark = _footnote_mark(line, layout, lowest, lines)
            if mark is not None:
                flush()
                note_id += 1
                _link_mark(lines, mark, note_id, lowest)
                blocks.append({"kind": "footnote", "mark": mark,
                               "id": note_id, "lines": [line],
                               "page": page_no, "y": line["base"]})
                continue
            text = plain_line(line)
            if not text:
                continue
            size = line["size"]
            bold = any("Bold" in s["font"] or s.get("flags", 0) & 16
                       for s in line["spans"])
            spaced = is_letter_spaced(line)
            numbered = bool(re.match(r"^[0-9০-৯]+[.)]?\s", text)) and \
                line["x0"] <= layout.body_l + 4
            if size >= layout.body_size * 1.25 or spaced and size > layout.body_size:
                flush()
                blocks.append({"kind": "h", "lines": [line], "spaced": spaced,
                               "page": page_no, "y": line["base"]})
                continue
            # Paragraph continuation: close below previous line, same size.
            if current is not None:
                prev = current["lines"][-1]
                gap = line["base"] - prev["base"]
                same = abs(size - prev["size"]) < 1.5
                starts_numbered = numbered and current.get("numbered")
                if same and gap < size * 2.2 and not starts_numbered and \
                        not (numbered and not current.get("numbered")
                             and len(current["lines"]) > 0 and gap > size * 1.6):
                    current["lines"].append(line)
                    if len(current["lines"]) > 1:
                        current["hang"] = max(
                            current.get("hang", 0),
                            line["x0"] - current["lines"][0]["x0"])
                    continue
                flush()
            current = {"kind": "p", "lines": [line], "page": page_no,
                       "y": line["base"], "numbered": numbered,
                       "hang": 0, "bold": bold}
        flush()
        blocks.append({"kind": "pagebreak", "page": page_no,
                       "number": page_number})
    return blocks
