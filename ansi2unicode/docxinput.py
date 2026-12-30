# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Word (.docx) input helpers: page fields, table property order."""

from __future__ import annotations

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

#: Schema order of w:tblPr children (CT_TblPr sequence).
TBLPR_ORDER = [
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize",
    "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd",
    "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption",
    "tblDescription", "tblPrChange",
]

_PAGE_FIELDS = ("PAGE", "NUMPAGES")


def _field_name(instr):
    words = (instr or "").strip().split()
    return words[0].upper() if words else ""


def _page_field_runs(root):
    """Runs belonging to PAGE / NUMPAGES fields under root (a paragraph
    or larger element): complex fields (begin..end, nested included)
    and simple fields. Other fields' runs are not returned."""
    w = lambda tag: f"{{{W}}}{tag}"
    found = []
    # Simple fields first.
    for fld in root.iter(w("fldSimple")):
        if _field_name(fld.get(w("instr"))) in _PAGE_FIELDS:
            found.extend(fld.iter(w("r")))
    # Complex fields: track a stack of (name_or_None, [runs]).
    stack = []
    for run in root.iter(w("r")):
        fld_char = run.find(w("fldChar"))
        instr = run.find(w("instrText"))
        if fld_char is not None and fld_char.get(w("fldCharType")) == "begin":
            stack.append([None, [run]])
            continue
        for level in stack:
            level[1].append(run)
        if instr is not None and stack and stack[-1][0] is None:
            name = _field_name(instr.text)
            if name:
                stack[-1][0] = name
        if fld_char is not None and fld_char.get(w("fldCharType")) == "end" and stack:
            name, runs = stack.pop()
            if name in _PAGE_FIELDS:
                found.extend(runs)
            elif stack:
                # Nested field inside another: its runs already counted
                # in the outer field only if that outer is a page field;
                # they were appended above before this end, so nothing
                # more to do.
                pass
    # De-duplicate, keep document order as found.
    seen, out = set(), []
    for run in found:
        if id(run) not in seen:
            seen.add(id(run))
            out.append(run)
    return out
