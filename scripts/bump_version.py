#!/usr/bin/env python3
"""Advance the ansi2unicode version by one step for the next release.

Version sequence: 1.0 -> 1.1 -> ... -> 1.9 -> 2.0 -> 2.1 -> ... -> 2.9 -> 3.0.
Several local changes pushed together are one increment, never one bump per
local edit. Documentation-only changes do not need a version bump.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT_FILE = ROOT / "ansi2unicode" / "__init__.py"
PYPROJECT_FILE = ROOT / "pyproject.toml"

_VERSION_RE = re.compile(r"^(\d+)\.([0-9])$")


def next_version(version: str) -> str:
    """Return the next version in the fixed single-step release sequence."""

    match = _VERSION_RE.match(version)
    if match is None:
        raise ValueError(
            f"invalid version {version!r}; expected MAJOR.MINOR with MINOR from 0 to 9"
        )
    major, minor = int(match.group(1)), int(match.group(2))
    if minor == 9:
        return f"{major + 1}.0"
    return f"{major}.{minor + 1}"


def current_version() -> str:
    text = INIT_FILE.read_text(encoding="utf-8")
    match = re.search(r'(?m)^__version__ = "([^"]+)"$', text)
    if match is None:
        raise RuntimeError(f"missing __version__ in {INIT_FILE}")
    return match.group(1)


def set_version(version: str) -> str:
    old = current_version()
    init_text = INIT_FILE.read_text(encoding="utf-8")
    INIT_FILE.write_text(
        re.sub(
            r'(?m)^__version__ = "[^"]+"$',
            f'__version__ = "{version}"',
            init_text,
            count=1,
        ),
        encoding="utf-8",
    )
    if PYPROJECT_FILE.is_file():
        project_text = PYPROJECT_FILE.read_text(encoding="utf-8")
        project_text, count = re.subn(
            r'(?m)^version = "[^"]+"$',
            f'version = "{version}"',
            project_text,
            count=1,
        )
        if count != 1:
            raise RuntimeError(f"could not update version in {PYPROJECT_FILE}")
        PYPROJECT_FILE.write_text(project_text, encoding="utf-8")
    return old


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the next version without editing files",
    )
    args = parser.parse_args()
    old = current_version()
    new = next_version(old)
    if args.dry_run:
        print(f"{old} -> {new}")
        return 0
    set_version(new)
    print(f"Updated ansi2unicode version: {old} -> {new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
