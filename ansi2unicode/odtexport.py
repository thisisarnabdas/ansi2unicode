# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenDocument Text (.odt) writer for converted documents.

Writes a standard ODF 1.2 package using only the Python standard library.
Text uses the bundled Noto Serif Bengali W94 families, embedded in the
package under Fonts/ so Bengali shaping stays consistent on other computers.
"""

from __future__ import annotations

import re
import struct
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from .docxexport import DIGITS_FONT, FONT_NAME

__all__ = ["write_odt"]

_ODT_MIME = "application/vnd.oasis.opendocument.text"
_ODF_VERSION = "1.2"
_NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "number": "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0",
    "svg": "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0",
    "meta": "urn:oasis:names:tc:opendocument:xmlns:meta:1.0",
    "dc": "http://purl.org/dc/elements/1.1/",
    "loext": "urn:org:documentfoundation:names:experimental:office:xmlns:loext:1.0",
}
_NS_DECL = " ".join(
    f'xmlns:{prefix}="{uri}"' for prefix, uri in _NS.items()
)
_XML_INVALID = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
)
_BN_DIGITS = "০১২৩৪৫৬৭৮৯"
_IMAGE_TYPES = {
    "png": "image/png",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "svg": "image/svg+xml",
}


def _clean(text) -> str:
    return _XML_INVALID.sub("", "" if text is None else str(text))


def _esc(text) -> str:
    return xml_escape(_clean(text))


def _attr(value) -> str:
    return xml_escape(_clean(value), {'"': "&quot;"})


def _cm_value(points: float) -> str:
    return f"{max(0.0, float(points)) * 2.54 / 72.0:.2f}cm"


def _bn(value) -> str:
    return "".join(
        _BN_DIGITS[int(char)] if char.isdigit() else char for char in str(value)
    )


def _image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read pixel width and height from PNG, JPEG, GIF or BMP bytes."""

    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", data[16:24])
        if width and height:
            return int(width), int(height)
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        width, height = struct.unpack("<HH", data[6:10])
        if width and height:
            return int(width), int(height)
    if data[:2] == b"BM" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        if width and height:
            return abs(int(width)), abs(int(height))
    if data[:2] == b"\xff\xd8":
        index = 2
        length = len(data)
        while index + 3 < length:
            if data[index] != 0xFF:
                index += 1
                continue
            while index < length and data[index] == 0xFF:
                index += 1
            if index >= length:
                break
            marker = data[index]
            index += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if index + 2 > length:
                break
            segment = int.from_bytes(data[index:index + 2], "big")
            if segment < 2:
                break
            if marker in (
                0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
            ) and index + 7 <= length:
                height = int.from_bytes(data[index + 3:index + 5], "big")
                width = int.from_bytes(data[index + 5:index + 7], "big")
                if width and height:
                    return int(width), int(height)
                break
            index += segment
    return None


def _image_type(data: bytes, declared: str) -> tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:2] == b"\xff\xd8":
        return "jpeg", "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:2] == b"BM":
        return "bmp", "image/bmp"
    ext = str(declared or "png").lower().lstrip(".")
    if ext == "jpg":
        ext = "jpeg"
    if ext not in _IMAGE_TYPES:
        ext = "png"
    return ext, _IMAGE_TYPES[ext]


class _OdtWriter:
    def __init__(self, doc, *, scale: float, title: str | None, fonts) -> None:
        self.doc = doc
        self.scale = scale if isinstance(scale, (int, float)) and scale > 0 else 0.9
        self.title = title or getattr(doc, "title", "") or "Document"
        self.body_size = max(9.0, float(getattr(doc, "body_size", 11.0) or 11.0) * self.scale)
        regular, bold, digits, digits_bold = (tuple(fonts or ()) + (None,) * 4)[:4]
        self.font_paths = (regular, bold, digits, digits_bold)
        self.files: dict[str, bytes] = {}
        self.media_types: dict[str, str] = {}
        self.font_faces = ""
        self.footer_font = FONT_NAME
        self.char_styles: dict[tuple, str] = {}
        self.para_styles: dict[tuple, str] = {}
        self.auto_styles: list[str] = []
        self.style_count = 0
        self.table_count = 0
        self.image_count = 0
        self.note_count = 0
        self.item_count = 0
        self.page_width = float(getattr(doc, "page_width", 595.0) or 595.0)
        self.page_height = float(getattr(doc, "page_height", 842.0) or 842.0)
        self.margin_left = float(getattr(doc, "margin_left", 72.0) or 72.0)
        self.margin_right = float(getattr(doc, "margin_right", 72.0) or 72.0)
        self.margin_top = float(getattr(doc, "margin_top", 72.0) or 72.0)
        self.margin_bottom = float(getattr(doc, "margin_bottom", 72.0) or 72.0)
        self.footnotes = getattr(doc, "footnotes", {}) or {}
        self._build_font_faces()

    # ------------------------------------------------------------------
    # Fonts and common style helpers
    # ------------------------------------------------------------------
    def _add_font_part(self, path_value, weight: str) -> str | None:
        if not path_value:
            return None
        path = Path(path_value)
        if not path.is_file():
            return None
        part = f"Fonts/{path.name}"
        if part not in self.files:
            self.files[part] = path.read_bytes()
            self.media_types[part] = "application/x-font-ttf"
        return part

    def _font_face_xml(
        self, family: str, entries: list[tuple[str, str]], *, generic: str = "roman"
    ) -> str:
        uris = []
        seen = set()
        for part, weight in entries:
            if not part or part in seen:
                continue
            seen.add(part)
            uris.append(
                f'<svg:font-face-uri xlink:href="{_attr(part)}" xlink:type="simple" '
                f'loext:font-style="normal" loext:font-weight="{weight}">'
                '<svg:font-face-format svg:string="truetype"/>'
                "</svg:font-face-uri>"
            )
        attrs = (
            f'style:name="{_attr(family)}" '
            f'svg:font-family="\'{_attr(family)}\'" '
            f'style:font-family-generic="{generic}" '
            'style:font-pitch="variable"'
        )
        if not uris:
            return f"<style:font-face {attrs}/>"
        return (
            f"<style:font-face {attrs}>"
            f"<svg:font-face-src>{''.join(uris)}</svg:font-face-src>"
            "</style:font-face>"
        )

    def _build_font_faces(self) -> None:
        regular, bold, digits, digits_bold = self.font_paths
        main_entries: list[tuple[str, str]] = []
        regular_part = self._add_font_part(regular, "normal")
        if regular_part:
            main_entries.append((regular_part, "normal"))
        bold_part = self._add_font_part(bold, "bold")
        if bold_part and bold_part != regular_part:
            main_entries.append((bold_part, "bold"))
        digits_entries: list[tuple[str, str]] = []
        digits_part = self._add_font_part(digits, "normal")
        if digits_part:
            digits_entries.append((digits_part, "normal"))
        digits_bold_part = self._add_font_part(digits_bold, "bold")
        if digits_bold_part and digits_bold_part != digits_part:
            digits_entries.append((digits_bold_part, "bold"))
        faces = [self._font_face_xml(FONT_NAME, main_entries)]
        if digits_entries:
            faces.append(self._font_face_xml(DIGITS_FONT, digits_entries))
            self.footer_font = DIGITS_FONT
        self.font_faces = "".join(faces)

    def _text_properties(
        self,
        *,
        font: str | None = None,
        size: float | None = None,
        bold: bool = False,
        italic: bool = False,
        position: str | None = None,
    ) -> str:
        attrs = []
        if font:
            attrs.extend(
                (
                    f'style:font-name="{_attr(font)}"',
                    f'style:font-name-asian="{_attr(font)}"',
                    f'style:font-name-complex="{_attr(font)}"',
                )
            )
        if size:
            value = f"{size:.1f}pt"
            attrs.extend(
                (
                    f'fo:font-size="{value}"',
                    f'style:font-size-asian="{value}"',
                    f'style:font-size-complex="{value}"',
                )
            )
        if bold:
            attrs.extend(
                (
                    'fo:font-weight="bold"',
                    'style:font-weight-asian="bold"',
                    'style:font-weight-complex="bold"',
                )
            )
        if italic:
            attrs.extend(
                (
                    'fo:font-style="italic"',
                    'style:font-style-asian="italic"',
                    'style:font-style-complex="italic"',
                )
            )
        if position:
            attrs.append(f'style:text-position="{position}"')
        return " ".join(attrs)

    def _next_style_name(self, prefix: str) -> str:
        self.style_count += 1
        return f"{prefix}{self.style_count}"

    def _char_style(self, run) -> str | None:
        bold = bool(getattr(run, "bold", False))
        italic = bool(getattr(run, "italic", False))
        vert = getattr(run, "vert", None)
        position = None
        if vert == "superscript":
            position = "super 58%"
        elif vert == "subscript":
            position = "sub 58%"
        if not (bold or italic or position):
            return None
        key = (bold, italic, position or "")
        cached = self.char_styles.get(key)
        if cached:
            return cached
        name = self._next_style_name("T")
        props = self._text_properties(bold=bold, italic=italic, position=position)
        self.auto_styles.append(
            f'<style:style style:name="{name}" style:family="text">'
            f"<style:text-properties {props}/>"
            "</style:style>"
        )
        self.char_styles[key] = name
        return name

    def _paragraph_style(
        self,
        block,
        *,
        base: str = "DASBody",
        align: str | None = None,
        indent_pt: float = 0.0,
        space_before_pt: float = 0.0,
    ) -> str:
        style_align = None
        if align:
            mapped = {
                "center": "center",
                "right": "right",
                "end": "right",
                "left": "left",
                "start": "left",
                "both": "justify",
                "justify": "justify",
            }.get(str(align).lower())
            if mapped:
                style_align = mapped
        indent = max(0.0, float(indent_pt or 0.0))
        before = max(0.0, float(space_before_pt or 0.0))
        if not (style_align or indent > 0.01 or before > 0.01):
            return base
        key = (base, style_align or "", round(indent, 2), round(before, 2))
        cached = self.para_styles.get(key)
        if cached:
            return cached
        name = self._next_style_name("P")
        props = []
        if style_align:
            props.append(f'fo:text-align="{style_align}"')
        if before > 0.01:
            props.append(f'fo:margin-top="{_cm_value(before)}"')
        if indent > 0.01:
            props.append(f'fo:text-indent="{_cm_value(indent)}"')
        self.auto_styles.append(
            f'<style:style style:name="{name}" style:family="paragraph" '
            f'style:parent-style-name="{base}">'
            f"<style:paragraph-properties {' '.join(props)}/>"
            "</style:style>"
        )
        self.para_styles[key] = name
        return name

    # ------------------------------------------------------------------
    # Inline content
    # ------------------------------------------------------------------
    def _inline_text(self, text: str, state: dict) -> str:
        if not text:
            return ""
        value = _clean(text)
        if not value:
            return ""
        if (
            "\t" not in value
            and "\n" not in value
            and "  " not in value
            and not value.startswith(" ")
        ):
            state["space"] = value.endswith(" ")
            state["empty"] = False
            return xml_escape(value)
        out: list[str] = []
        chunk: list[str] = []

        def flush() -> None:
            if chunk:
                out.append(xml_escape("".join(chunk)))
                chunk.clear()

        index = 0
        while index < len(value):
            char = value[index]
            if char == " ":
                end = index
                while end < len(value) and value[end] == " ":
                    end += 1
                flush()
                count = end - index
                if state["space"] or state["empty"]:
                    attr = f' text:c="{count}"' if count > 1 else ""
                    out.append(f"<text:s{attr}/>")
                else:
                    out.append(" ")
                    if count > 1:
                        out.append(f'<text:s text:c="{count - 1}"/>')
                state["space"] = True
                index = end
            elif char == "\t":
                flush()
                out.append("<text:tab/>")
                state["space"] = False
                state["empty"] = False
                index += 1
            elif char == "\n":
                flush()
                out.append("<text:line-break/>")
                state["space"] = False
                state["empty"] = True
                index += 1
            else:
                chunk.append(char)
                state["space"] = False
                state["empty"] = False
                index += 1
        flush()
        return "".join(out)

    def _note_xml(self, note_id, state: dict) -> str:
        self.note_count += 1
        number = self.note_count
        note_key = str(note_id)
        runs = self.footnotes.get(note_key)
        if runs is None:
            runs = self.footnotes.get(note_id, [])
        paragraphs = []
        paras = [runs] if runs and not isinstance(runs[0], (list, tuple)) else list(runs or [])
        for note_runs in paras:
            inner_state = {"space": False, "empty": True}
            content = self._render_runs(note_runs, inner_state, allow_notes=False)
            paragraphs.append(
                f'<text:p text:style-name="DASFootnote">{content}</text:p>'
            )
        if not paragraphs:
            paragraphs.append('<text:p text:style-name="DASFootnote"/>')
        return (
            f'<text:note text:id="ftn{number}" text:note-class="footnote">'
            f"<text:note-citation>{_bn(number)}</text:note-citation>"
            f"<text:note-body>{''.join(paragraphs)}</text:note-body>"
            "</text:note>"
        )

    def _render_runs(self, runs, state: dict, *, allow_notes: bool = True) -> str:
        out = []
        for run in runs or []:
            text = getattr(run, "text", "") or ""
            note = getattr(run, "note", None)
            if text:
                content = self._inline_text(text, state)
                style = self._char_style(run)
                if style and text.strip():
                    out.append(
                        f'<text:span text:style-name="{style}">{content}</text:span>'
                    )
                else:
                    out.append(content)
            if allow_notes and note is not None:
                out.append(self._note_xml(note, state))
                state["space"] = False
                state["empty"] = False
        return "".join(out)

    # ------------------------------------------------------------------
    # Block writers
    # ------------------------------------------------------------------
    def _heading_block(self, block) -> str:
        level = max(1, min(6, int(getattr(block, "level", 1) or 1)))
        style = self._paragraph_style(
            block,
            base=f"DASHeading{level}",
            align=getattr(block, "align", "") or None,
            indent_pt=getattr(block, "indent", 0.0) or 0.0,
            space_before_pt=getattr(block, "space_before", 0.0) or 0.0,
        )
        state = {"space": False, "empty": True}
        inner = self._render_runs(getattr(block, "runs", []), state)
        return (
            f'<text:h text:style-name="{style}" '
            f'text:outline-level="{level}">{inner}</text:h>'
        )

    def _paragraph_block(self, block) -> str:
        style = self._paragraph_style(
            block,
            base="DASBody",
            align=getattr(block, "align", "") or None,
            indent_pt=getattr(block, "indent", 0.0) or 0.0,
            space_before_pt=getattr(block, "space_before", 0.0) or 0.0,
        )
        state = {"space": False, "empty": True}
        inner = self._render_runs(getattr(block, "runs", []), state)
        return f'<text:p text:style-name="{style}">{inner}</text:p>'

    def _image_size_cm(self, block, data: bytes) -> tuple[float, float]:
        max_width_pt = max(
            72.0,
            self.page_width - self.margin_left - self.margin_right,
        )
        max_height_pt = max(
            72.0,
            (self.page_height - self.margin_top - self.margin_bottom) * 0.75,
        )
        bbox = getattr(block, "bbox", None)
        width_pt = height_pt = None
        if bbox is not None:
            try:
                width_pt = float(bbox.x1) - float(bbox.x0)
                height_pt = float(bbox.y1) - float(bbox.y0)
            except Exception:
                width_pt = height_pt = None
        if width_pt is None or height_pt is None or width_pt <= 1 or height_pt <= 1:
            pixels = _image_dimensions(data)
            if pixels:
                width_pt = pixels[0] * 72.0 / 96.0
                height_pt = pixels[1] * 72.0 / 96.0
            else:
                width_pt, height_pt = 340.0, 255.0
        scale = min(
            1.0,
            max_width_pt / width_pt,
            max_height_pt / height_pt,
        )
        width_pt *= scale
        height_pt *= scale
        return width_pt * 2.54 / 72.0, height_pt * 2.54 / 72.0

    def _image_block(self, block) -> str:
        data = getattr(block, "image", b"") or b""
        ext, mime = _image_type(data, getattr(block, "image_ext", "png"))
        self.image_count += 1
        part = f"Pictures/image{self.image_count}.{ext}"
        self.files[part] = data
        self.media_types[part] = mime
        width_cm, height_cm = self._image_size_cm(block, data)
        style_name = self._next_style_name("Gr")
        self.auto_styles.append(
            f'<style:style style:name="{style_name}" style:family="graphic">'
            '<style:graphic-properties style:horizontal-pos="center" '
            'style:horizontal-rel="paragraph" style:wrap="none" '
            'style:vertical-pos="top" style:vertical-rel="baseline" '
            'fo:margin-top="0.15cm" fo:margin-bottom="0.15cm"/>'
            "</style:style>"
        )
        return (
            '<text:p text:style-name="DASImage">'
            f'<draw:frame draw:style-name="{style_name}" '
            f'draw:name="Image{self.image_count}" text:anchor-type="as-char" '
            f'svg:width="{width_cm:.2f}cm" svg:height="{height_cm:.2f}cm" '
            'draw:z-index="0">'
            f'<draw:image xlink:href="{_attr(part)}" xlink:type="simple" '
            'xlink:show="embed" xlink:actuate="onLoad"/>'
            "</draw:frame></text:p>"
        )

    def _table_block(self, block) -> str:
        self.table_count += 1
        table_no = self.table_count
        cells_grid = getattr(block, "cells", None)
        rows_source = cells_grid or [
            [{"text": text, "colspan": 1, "rowspan": 1} for text in row]
            for row in (getattr(block, "rows", None) or [])
        ]
        if not rows_source:
            return ""
        total_cols = 0
        for row in rows_source:
            width = 0
            for cell in row:
                try:
                    width += max(1, int(cell.get("colspan", 1) or 1))
                except Exception:
                    width += 1
            total_cols = max(total_cols, width)
        total_cols = max(1, total_cols)

        available_pt = max(
            72.0,
            self.page_width - self.margin_left - self.margin_right,
        )
        col_width_cm = available_pt * 2.54 / 72.0 / total_cols
        table_style = f"Tbl{table_no}"
        col_style = f"Tbl{table_no}Col"
        cell_style = f"Tbl{table_no}Cell"
        border = 'fo:border="0.5pt solid #808080" ' if getattr(block, "grid", False) else ""
        self.auto_styles.append(
            f'<style:style style:name="{table_style}" style:family="table">'
            f'<style:table-properties style:width="{_cm_value(available_pt)}" '
            'table:align="margins"/>'
            "</style:style>"
        )
        self.auto_styles.append(
            f'<style:style style:name="{col_style}" style:family="table-column">'
            f'<style:table-column-properties style:column-width="{col_width_cm:.2f}cm"/>'
            "</style:style>"
        )
        self.auto_styles.append(
            f'<style:style style:name="{cell_style}" style:family="table-cell">'
            f'<style:table-cell-properties fo:padding="0.12cm" '
            f'style:vertical-align="top" {border}/>'
            "</style:style>"
        )
        out = [
            f'<table:table table:name="Table{table_no}" '
            f'table:style-name="{table_style}">'
        ]
        out.extend(
            f'<table:table-column table:style-name="{col_style}"/>'
            for _ in range(total_cols)
        )

        active: dict[int, int] = {}
        for row in rows_source:
            row_cells = list(row)
            cell_index = 0
            col = 0
            row_xml = []
            next_active: dict[int, int] = {}
            for occupied_col, remaining in active.items():
                if remaining > 1:
                    next_active[occupied_col] = remaining - 1
            while col < total_cols:
                if col in active:
                    row_xml.append("<table:covered-table-cell/>")
                    col += 1
                    continue
                if cell_index >= len(row_cells):
                    row_xml.append(
                        f'<table:table-cell table:style-name="{cell_style}">'
                        '<text:p text:style-name="DASCellText"/></table:table-cell>'
                    )
                    col += 1
                    continue
                cell = row_cells[cell_index]
                cell_index += 1
                try:
                    colspan = max(1, int(cell.get("colspan", 1) or 1))
                except Exception:
                    colspan = 1
                try:
                    rowspan = max(1, int(cell.get("rowspan", 1) or 1))
                except Exception:
                    rowspan = 1
                colspan = min(colspan, total_cols - col)
                attrs = f' table:style-name="{cell_style}"'
                if colspan > 1:
                    attrs += f' table:number-columns-spanned="{colspan}"'
                if rowspan > 1:
                    attrs += f' table:number-rows-spanned="{rowspan}"'
                text = _clean(cell.get("text", ""))
                lines = text.split("\n")
                paragraphs = []
                for line in lines:
                    state = {"space": False, "empty": True}
                    content = self._inline_text(line, state)
                    paragraphs.append(
                        f'<text:p text:style-name="DASCellText">{content}</text:p>'
                    )
                if not paragraphs:
                    paragraphs.append(
                        '<text:p text:style-name="DASCellText"/>'
                    )
                row_xml.append(
                    f"<table:table-cell{attrs}>{''.join(paragraphs)}</table:table-cell>"
                )
                for extra in range(1, colspan):
                    row_xml.append("<table:covered-table-cell/>")
                if rowspan > 1:
                    for occupied_col in range(col, min(total_cols, col + colspan)):
                        next_active[occupied_col] = max(
                            next_active.get(occupied_col, 0), rowspan - 1
                        )
                col += colspan
            out.append("<table:table-row>" + "".join(row_xml) + "</table:table-row>")
            active = next_active
        out.append("</table:table>")
        return "".join(out)

    # ------------------------------------------------------------------
    # Document parts
    # ------------------------------------------------------------------
    def _body_xml(self) -> str:
        blocks = getattr(self.doc, "blocks", []) or []
        rendered = []
        for block in blocks:
            kind = getattr(block, "kind", "")
            if kind == "heading":
                rendered.append(self._heading_block(block))
            elif kind == "para":
                rendered.append(self._paragraph_block(block))
            elif kind == "table":
                table = self._table_block(block)
                if table:
                    rendered.append(table)
            elif kind == "image":
                rendered.append(self._image_block(block))
            elif kind == "pagebreak":
                rendered.append('<text:p text:style-name="DASPageBreak"/>')
            elif kind == "footnote":
                continue
            else:
                text = getattr(block, "text", "")
                if text:
                    style = self._paragraph_style(block)
                    state = {"space": False, "empty": True}
                    rendered.append(
                        f'<text:p text:style-name="{style}">'
                        f'{self._inline_text(text, state)}</text:p>'
                    )
        if not rendered:
            rendered.append('<text:p text:style-name="DASBody"/>')
        return "".join(rendered)

    def _content_xml(self, body: str) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<office:document-content {_NS_DECL} '
            f'office:version="{_ODF_VERSION}">'
            "<office:scripts/>"
            f"<office:font-face-decls>{self.font_faces}</office:font-face-decls>"
            f"<office:automatic-styles>{''.join(self.auto_styles)}</office:automatic-styles>"
            f"<office:body><office:text>{body}</office:text></office:body>"
            "</office:document-content>"
        )

    def _named_paragraph_style(
        self,
        name: str,
        props: str,
        text_props: str,
    ) -> str:
        return (
            f'<style:style style:name="{name}" style:family="paragraph">'
            f"<style:paragraph-properties {props}/>"
            f"<style:text-properties {text_props}/>"
            "</style:style>"
        )

    def _styles_xml(self) -> str:
        body_font_props = self._text_properties(font=FONT_NAME, size=self.body_size)
        default_style = (
            '<style:default-style style:family="paragraph">'
            '<style:paragraph-properties fo:line-height="140%" '
            'fo:margin-top="0cm" fo:margin-bottom="0cm"/>'
            f"<style:text-properties {body_font_props}/>"
            "</style:default-style>"
        )
        body_style = self._named_paragraph_style(
            "DASBody",
            'fo:text-align="justify" fo:line-height="140%" '
            'fo:margin-top="0cm" fo:margin-bottom="0.15cm" '
            'fo:orphans="2" fo:widows="2"',
            body_font_props,
        )
        heading_sizes = (1.75, 1.45, 1.25, 1.12, 1.08, 1.05)
        heading_styles = []
        for level, factor in enumerate(heading_sizes, 1):
            size = max(10.0, self.body_size * factor)
            props = self._text_properties(
                font=FONT_NAME, size=size, bold=True
            )
            heading_styles.append(
                self._named_paragraph_style(
                    f"DASHeading{level}",
                    'fo:text-align="center" fo:line-height="120%" '
                    f'fo:margin-top="{0.45 if level <= 2 else 0.3:.2f}cm" '
                    'fo:margin-bottom="0.20cm" fo:keep-with-next="always"',
                    props,
                )
            )
        footnote_size = max(8.0, self.body_size * 0.85)
        styles = [
            default_style,
            body_style,
            *heading_styles,
            self._named_paragraph_style(
                "DASFootnote",
                'fo:text-align="left" fo:line-height="120%" '
                'fo:margin-top="0cm" fo:margin-bottom="0.08cm"',
                self._text_properties(font=FONT_NAME, size=footnote_size),
            ),
            self._named_paragraph_style(
                "DASCellText",
                'fo:text-align="left" fo:line-height="125%" '
                'fo:margin-top="0cm" fo:margin-bottom="0cm"',
                body_font_props,
            ),
            self._named_paragraph_style(
                "DASImage",
                'fo:text-align="center" fo:line-height="100%" '
                'fo:margin-top="0.15cm" fo:margin-bottom="0.15cm"',
                body_font_props,
            ),
            self._named_paragraph_style(
                "DASPageBreak",
                'fo:line-height="100%" fo:margin-top="0cm" fo:margin-bottom="0cm" '
                'fo:break-before="page"',
                self._text_properties(font=FONT_NAME, size=1.0),
            ),
            self._named_paragraph_style(
                "DASFooter",
                'fo:text-align="center" fo:line-height="100%" '
                'fo:margin-top="0cm" fo:margin-bottom="0cm"',
                self._text_properties(
                    font=self.footer_font, size=max(8.0, self.body_size * 0.9)
                ),
            ),
        ]
        width_cm = self.page_width * 2.54 / 72.0
        height_cm = self.page_height * 2.54 / 72.0
        orientation = "landscape" if width_cm > height_cm else "portrait"
        footer_style = ""
        footer_xml = ""
        if getattr(self.doc, "has_page_numbers", False):
            footer_style = (
                "<style:footer-style>"
                '<style:header-footer-properties fo:min-height="0.45cm" '
                'fo:margin-top="0.30cm" fo:margin-left="0cm" fo:margin-right="0cm" '
                'fo:dynamic-spacing="false"/>'
                "</style:footer-style>"
            )
            footer_xml = (
                "<style:footer>"
                '<text:p text:style-name="DASFooter">'
                '<text:page-number text:select-page="current">1</text:page-number>'
                "</text:p>"
                "</style:footer>"
            )
        page_layout = (
            '<style:page-layout style:name="pm1">'
            '<style:page-layout-properties '
            f'fo:page-width="{width_cm:.2f}cm" fo:page-height="{height_cm:.2f}cm" '
            f'style:print-orientation="{orientation}" '
            f'fo:margin-top="{_cm_value(self.margin_top)}" '
            f'fo:margin-bottom="{_cm_value(self.margin_bottom)}" '
            f'fo:margin-left="{_cm_value(self.margin_left)}" '
            f'fo:margin-right="{_cm_value(self.margin_right)}" '
            'style:writing-mode="lr-tb"/>'
            f"{footer_style}"
            "</style:page-layout>"
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<office:document-styles {_NS_DECL} '
            f'office:version="{_ODF_VERSION}">'
            f"<office:font-face-decls>{self.font_faces}</office:font-face-decls>"
            f"<office:styles>{''.join(styles)}</office:styles>"
            f"<office:automatic-styles>{page_layout}</office:automatic-styles>"
            "<office:master-styles>"
            '<style:master-page style:name="Standard" style:page-layout-name="pm1">'
            f"{footer_xml}"
            "</style:master-page>"
            "</office:master-styles>"
            "</office:document-styles>"
        )

    def _meta_xml(self) -> str:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<office:document-meta {_NS_DECL} office:version="{_ODF_VERSION}">'
            "<office:meta>"
            "<meta:generator>DAS Keyboard ansi2unicode</meta:generator>"
            f"<dc:title>{_esc(self.title)}</dc:title>"
            "<dc:language>bn</dc:language>"
            f"<meta:creation-date>{timestamp}</meta:creation-date>"
            "</office:meta></office:document-meta>"
        )

    def _settings_xml(self) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<office:document-settings {_NS_DECL} office:version="{_ODF_VERSION}">'
            "<office:settings/>"
            "</office:document-settings>"
        )

    def _manifest_xml(self) -> str:
        entries = [
            '<manifest:file-entry manifest:full-path="/" '
            f'manifest:version="{_ODF_VERSION}" manifest:media-type="{_ODT_MIME}"/>',
            '<manifest:file-entry manifest:full-path="content.xml" '
            'manifest:media-type="text/xml"/>',
            '<manifest:file-entry manifest:full-path="styles.xml" '
            'manifest:media-type="text/xml"/>',
            '<manifest:file-entry manifest:full-path="meta.xml" '
            'manifest:media-type="text/xml"/>',
            '<manifest:file-entry manifest:full-path="settings.xml" '
            'manifest:media-type="text/xml"/>',
        ]
        for part in sorted(self.media_types):
            entries.append(
                f'<manifest:file-entry manifest:full-path="{_attr(part)}" '
                f'manifest:media-type="{_attr(self.media_types[part])}"/>'
            )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<manifest:manifest '
            'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
            f'manifest:version="{_ODF_VERSION}">'
            f"{''.join(entries)}"
            "</manifest:manifest>"
        )

    def write(self, path) -> str:
        body = self._body_xml()
        content = self._content_xml(body)
        parts = {
            "content.xml": content.encode("utf-8"),
            "styles.xml": self._styles_xml().encode("utf-8"),
            "meta.xml": self._meta_xml().encode("utf-8"),
            "settings.xml": self._settings_xml().encode("utf-8"),
            "META-INF/manifest.xml": self._manifest_xml().encode("utf-8"),
        }
        for part in sorted(self.media_types):
            parts[part] = self.files[part]
        with zipfile.ZipFile(path, "w") as archive:
            mime_info = zipfile.ZipInfo("mimetype")
            mime_info.compress_type = zipfile.ZIP_STORED
            archive.writestr(mime_info, _ODT_MIME)
            for name in (
                "content.xml",
                "styles.xml",
                "meta.xml",
                "settings.xml",
                "META-INF/manifest.xml",
            ):
                archive.writestr(
                    name, parts[name], compress_type=zipfile.ZIP_DEFLATED
                )
            for name in sorted(self.media_types):
                archive.writestr(
                    name, parts[name], compress_type=zipfile.ZIP_DEFLATED
                )
        return str(path)


def write_odt(
    doc,
    path,
    *,
    scale: float = 0.9,
    title: str | None = None,
    fonts=(None, None, None, None),
) -> str:
    """Write a Document model as an OpenDocument Text package."""

    return _OdtWriter(doc, scale=scale, title=title, fonts=fonts).write(path)
