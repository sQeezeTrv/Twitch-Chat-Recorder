from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame

from gui.theme import THEMES
from gui.theme_editor import ThemeEditorPage


class ThemeEditorOwner:
    def __init__(self):
        self._tokens = dict(THEMES["dark"])
        self._theme_preferences = {
            "font_family": "", "font_size": 10, "glass": False,
            "glass_opacity": 82, "corner_radius": 12, "density": 6,
            "background_image": "", "background_opacity": 45,
        }
        self.previews = []

    def preview_theme_editor(self, tokens, preferences):
        self.previews.append((dict(tokens), dict(preferences)))


class ThemeEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_page_builds_two_settings_style_subtabs(self):
        owner = ThemeEditorOwner()
        page = ThemeEditorPage(owner)
        self.assertEqual(page.tabs.count(), 2)
        self.assertEqual(page.tabs.tabText(0), "Готовые темы")
        self.assertEqual(page.tabs.tabText(1), "Полный редактор")
        self.assertGreaterEqual(page.profile_combo.count(), 1)
        self.assertEqual(page._preview_timer.interval(), 160)
        self.assertGreaterEqual(len(page.findChildren(QFrame)), 1)
        page.close()

    def test_rainbow_preset_updates_live_preview(self):
        owner = ThemeEditorOwner()
        page = ThemeEditorPage(owner)
        page._select_preset("Blue")
        self.assertEqual(page.theme_tokens["accent"], "#38bdf8")
        self.assertTrue(owner.previews)
        self.assertEqual(owner.previews[-1][0]["accent"], "#38bdf8")
        page.close()


if __name__ == "__main__":
    unittest.main()
