# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the single-step ansi2unicode version policy."""

from __future__ import annotations

import importlib.util
import re
import unittest
from pathlib import Path

import ansi2unicode

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "bump_version.py"


def load_bump_module():
    spec = importlib.util.spec_from_file_location("ansi2unicode_bump_version", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VersioningTests(unittest.TestCase):
    def test_next_version_sequence(self):
        bump = load_bump_module()
        self.assertEqual(bump.next_version("1.0"), "1.1")
        self.assertEqual(bump.next_version("1.8"), "1.9")
        self.assertEqual(bump.next_version("1.9"), "2.0")
        self.assertEqual(bump.next_version("2.9"), "3.0")
        with self.assertRaises(ValueError):
            bump.next_version("1.10")

    def test_version_matches_pyproject(self):
        version = ansi2unicode.__version__
        self.assertRegex(version, r"^\d+\.[0-9]$")
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertRegex(pyproject, rf'(?m)^version = "{re.escape(version)}"$')


if __name__ == "__main__":
    unittest.main()
