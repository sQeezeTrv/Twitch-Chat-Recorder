import unittest

from gui.theme_manager import BUILTIN_PRESETS, COLOR_KEYS, validate_theme, theme_contrast_report


class ThemeManagerTests(unittest.TestCase):
    def test_all_rainbow_presets_are_available(self):
        expected = {"Red", "Orange", "Yellow", "Green", "Blue", "Indigo", "Violet"}
        self.assertTrue(expected.issubset(BUILTIN_PRESETS))
        for name in expected:
            self.assertEqual(set(validate_theme(BUILTIN_PRESETS[name])), set(COLOR_KEYS))

    def test_theme_validation_rejects_missing_or_invalid_colors(self):
        with self.assertRaises(ValueError):
            validate_theme({})
        invalid = dict(BUILTIN_PRESETS["Red"])
        invalid["accent"] = "red"
        with self.assertRaises(ValueError):
            validate_theme(invalid)

    def test_theme_validation_normalizes_hex_case(self):
        theme = dict(BUILTIN_PRESETS["Blue"])
        theme["accent"] = "#ABCDEF"
        self.assertEqual(validate_theme(theme)["accent"], "#abcdef")

    def test_contrast_report_returns_all_expected_pairs(self):
        report = theme_contrast_report(BUILTIN_PRESETS["Midnight Purple"])
        self.assertEqual(set(report), {"text", "muted", "accent"})
        self.assertTrue(all(value >= 1.0 for value in report.values()))


if __name__ == "__main__":
    unittest.main()
