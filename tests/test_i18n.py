"""Tests for system-locale i18n detection and 100% Portuguese catalog completeness."""

from __future__ import annotations

import ast
import glob
from pathlib import Path
import unittest

from rondino import i18n
from rondino.i18n_pt import TRANSLATIONS


class TestI18n(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.set_language(i18n.detect_system_language())

    def test_detect_system_language_rules(self) -> None:
        # Portuguese variants -> pt
        for env in (
            {"LANG": "pt_BR.UTF-8"},
            {"LANG": "pt_PT.UTF-8"},
            {"LANG": "pt"},
            {"LC_ALL": "pt_BR.UTF-8", "LANG": "en_US.UTF-8"},
            {"LC_MESSAGES": "pt_PT.utf8", "LANG": "en_US.UTF-8"},
            {"LANGUAGE": "pt_BR:en_US", "LANG": "en_US.UTF-8"},
            {"RONDINO_LANG": "pt"},
        ):
            self.assertEqual(i18n.detect_system_language(env), "pt", f"Failed for {env}")

        # English & any other non-Portuguese locale -> en (default)
        for env in (
            {"LANG": "en_US.UTF-8"},
            {"LANG": "en_GB.UTF-8"},
            {"LANG": "es_ES.UTF-8"},
            {"LANG": "fr_FR.UTF-8"},
            {"LANG": "de_DE.UTF-8"},
            {"LANG": "ja_JP.UTF-8"},
            {"LANG": "C.UTF-8"},
            {"LANGUAGE": "es:pt_BR", "LANG": "pt_BR.UTF-8"},
            {"RONDINO_LANG": "en", "LANG": "pt_BR.UTF-8"},
            {},
        ):
            self.assertEqual(i18n.detect_system_language(env), "en", f"Failed for {env}")

    def test_translate_and_plural_helpers(self) -> None:
        i18n.set_language("en")
        self.assertEqual(i18n._("Albums"), "Albums")
        self.assertEqual(i18n.n_("track", "tracks", 1), "track")
        self.assertEqual(i18n.n_("track", "tracks", 3), "tracks")

        i18n.set_language("pt")
        self.assertEqual(i18n._("Albums"), "Álbuns")
        self.assertEqual(i18n.n_("track", "tracks", 1), "faixa")
        self.assertEqual(i18n.n_("track", "tracks", 3), "faixas")

    def test_all_used_keys_exist_in_portuguese_catalog(self) -> None:
        root = Path(__file__).resolve().parent.parent
        files = sorted(
            glob.glob(str(root / "rondino" / "*.py"))
            + glob.glob(str(root / "rondino" / "widgets" / "*.py"))
        )
        missing: list[tuple[str, int, str]] = []
        non_literal: list[tuple[str, int, str]] = []
        for fpath in files:
            if fpath.endswith(("i18n.py", "i18n_pt.py")):
                continue
            tree = ast.parse(Path(fpath).read_text(encoding="utf-8"), fpath)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    if node.func.id == "_" and node.args:
                        a0 = node.args[0]
                        if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                            if a0.value not in TRANSLATIONS:
                                missing.append((fpath, node.lineno, a0.value))
                        else:
                            non_literal.append((fpath, node.lineno, "_"))
                    elif node.func.id == "n_" and len(node.args) >= 2:
                        for arg in node.args[:2]:
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                if arg.value not in TRANSLATIONS:
                                    missing.append((fpath, node.lineno, arg.value))
                            else:
                                non_literal.append((fpath, node.lineno, "n_"))

        self.assertEqual(non_literal, [], f"Non-literal i18n calls found: {non_literal}")
        self.assertEqual(missing, [], f"Missing PT translations: {missing}")


if __name__ == "__main__":
    unittest.main()
