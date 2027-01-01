# Copyright (C) 2026 Arnab Das
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Command-line interface: Bangla ANSI -> Unicode, text and documents."""

from __future__ import annotations

import sys
from pathlib import Path

from ._convert import convert_text
from ._diagnostics import diagnose_ansi
from ._documents import convert_file
from ._encoding import decode_legacy_bytes, read_legacy_text

_FORMATS = ("pdf", "docx", "epub", "md", "html")
_USAGE = """usage: ansi2unicode [options] FILE...

Convert Bangla Classic ANSI to Unicode.
Without FILE, converts text from stdin.

options:
  -o, --out-dir DIR     output folder (default: .)
  -f, --formats FMT...  outputs: pdf docx epub md html, separated by
                        spaces or commas, or by repeating -f
                        (default: the input's format)
  --scale FACTOR        font-size factor for PDF/DOCX (default: 0.9)
  --title TITLE         EPUB title (default: first heading)
  --font-dir DIR        folder with replacement Bengali fonts
  --keep-latin WORD|FILE  English word kept as typed, or a file
                        listing such words; repeatable
  --diagnostics         report unknown codes / repeated or orphan
                        vowel signs on stderr (text mode)
  --strict              with --diagnostics, exit 1 if any reported

Text files and stdin are read with encoding detection (UTF-8,
UTF-16, Windows-1252, Latin-1) so legacy ANSI bytes are not lost.
English spans marked ⟦...⟧ are kept as typed.
  -h, --help            show this help
"""


def _keep_latin(values):
    words = []
    for value in values:
        path = Path(value)
        if path.is_file():
            for line in read_legacy_text(path)[0].splitlines():
                words += line.split("#", 1)[0].split()
        else:
            words.append(value)
    return words


def _parse(argv):
    """Manual parse so -f takes following format words only:
    '-f md epub a.pdf' and 'a.pdf -f md epub' both work."""
    files, formats = [], None
    opts = {"out_dir": ".", "scale": 0.9, "title": None,
            "font_dir": None, "keep_latin": [],
            "diagnostics": False, "strict": False}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            print(_USAGE)
            return None
        elif arg in ("-f", "--formats"):
            if formats is None:
                formats = []
            i += 1
            while i < len(argv):
                parts = [p for p in argv[i].replace(",", " ").split() if p]
                if parts and all(p.lower() in _FORMATS for p in parts):
                    formats += [p.lower() for p in parts]
                    i += 1
                else:
                    break
            continue
        elif arg.startswith("--formats="):
            if formats is None:
                formats = []
            formats += [p.lower() for p in
                        arg.split("=", 1)[1].replace(",", " ").split() if p]
        elif arg in ("-o", "--out-dir"):
            i += 1
            opts["out_dir"] = argv[i]
        elif arg.startswith("--out-dir="):
            opts["out_dir"] = arg.split("=", 1)[1]
        elif arg == "--scale":
            i += 1
            opts["scale"] = float(argv[i])
        elif arg.startswith("--scale="):
            opts["scale"] = float(arg.split("=", 1)[1])
        elif arg == "--title":
            i += 1
            opts["title"] = argv[i]
        elif arg.startswith("--title="):
            opts["title"] = arg.split("=", 1)[1]
        elif arg == "--font-dir":
            i += 1
            opts["font_dir"] = argv[i]
        elif arg.startswith("--font-dir="):
            opts["font_dir"] = arg.split("=", 1)[1]
        elif arg == "--keep-latin":
            i += 1
            opts["keep_latin"].append(argv[i])
        elif arg.startswith("--keep-latin="):
            opts["keep_latin"].append(arg.split("=", 1)[1])
        elif arg == "--diagnostics":
            opts["diagnostics"] = True
        elif arg == "--strict":
            opts["strict"] = True
            opts["diagnostics"] = True
        elif arg == "--":
            files += argv[i + 1:]
            break
        elif arg.startswith("-") and arg != "-":
            print(f"error: unknown option {arg}", file=sys.stderr)
            return False
        else:
            files.append(arg)
        i += 1
    return files, formats, opts


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    parsed = _parse(list(sys.argv[1:] if argv is None else argv))
    if parsed is None:
        return 0
    if parsed is False:
        return 2
    files, formats, opts = parsed
    keep = _keep_latin(opts.pop("keep_latin"))
    diagnostics = opts.pop("diagnostics")
    strict = opts.pop("strict")

    def convert_plain(text):
        """Text-mode conversion with diagnostics; returns status."""
        problems = []
        if diagnostics:
            problems = diagnose_ansi(text, keep_latin=keep)
            for problem in problems:
                print(f"diagnostic: {problem}", file=sys.stderr)
        result = convert_text(text, keep_latin=keep)
        sys.stdout.write(result)
        return 1 if strict and problems else 0

    if not files:
        buffer = getattr(sys.stdin, "buffer", None)
        if buffer is not None:
            text, _enc = decode_legacy_bytes(buffer.read())
        else:
            text = sys.stdin.read()
        try:
            return convert_plain(text)
        except Exception as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    status = 0
    for name in files:
        try:
            if Path(name).suffix.lower() in (".pdf", ".docx"):
                paths = convert_file(name, opts["out_dir"],
                                     formats=formats,
                                     scale=opts["scale"],
                                     title=opts["title"],
                                     font_dir=opts["font_dir"],
                                     keep_latin=keep)
                for path in paths.values():
                    print(path)
            else:
                text, _enc = read_legacy_text(name)
                if convert_plain(text):
                    status = 1
        except Exception as error:
            print(f"error: {error}", file=sys.stderr)
            status = 1
    return status
