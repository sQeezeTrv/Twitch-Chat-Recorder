from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from gui.theme import THEMES
from gui.theme_editor import ThemeEditorDialog


class ThemeEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_builds_and_builtin_preset_previews(self):
        previews = []
        dialog = ThemeEditorDialog(None, THEMES["dark"], previews.append)
        self.assertGreaterEqual(dialog.preset.count(), 4)
        dialog._load_preset("Deep Ocean")
        self.assertEqual(dialog.theme_tokens["accent"], "#38bdf8")
        self.assertEqual(previews[-1]["accent"], "#38bdf8")
        dialog.close()


if __name__ == "__main__":
    unittest.main()
