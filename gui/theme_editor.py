"""A small live-preview theme editor for the desktop application."""
from __future__ import annotations

import json

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QColorDialog, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
    QWidget,
)

from ._common import *
from .theme_manager import BUILTIN_PRESETS, COLOR_KEYS, theme_contrast_report, validate_theme


LABELS = {
    "bg": "Фон окна", "surface": "Карточки", "surface_alt": "Вторичный фон",
    "border": "Границы", "border_strong": "Выделенные границы", "text": "Основной текст",
    "muted": "Вторичный текст", "accent": "Акцент", "accent_hover": "Акцент при наведении",
    "accent_text": "Текст на акценте", "accent_soft": "Мягкий акцент",
    "danger": "Ошибка", "danger_soft": "Фон ошибки", "success": "Успех",
    "success_soft": "Фон успеха", "warning": "Предупреждение",
    "warning_soft": "Фон предупреждения", "link": "Ссылки",
    "selection": "Выделение", "log_bg": "Фон журнала",
}


class ThemeEditorDialog(QDialog):
    def __init__(self, parent, initial_tokens: dict, preview_callback):
        super().__init__(parent)
        self.setWindowTitle("Редактор темы")
        self.setMinimumWidth(520)
        self._preview_callback = preview_callback
        self._initial = validate_theme(initial_tokens)
        self.theme_tokens = dict(self._initial)
        self._buttons = {}
        root = QVBoxLayout(self)
        root.addWidget(QLabel("Выбери готовую тему или настрой отдельные цвета. Изменения видны сразу."))

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Пресет"))
        self.preset = QComboBox()
        self.preset.addItems(BUILTIN_PRESETS.keys())
        preset_row.addWidget(self.preset, 1)
        root.addLayout(preset_row)
        self.preset.currentTextChanged.connect(self._load_preset)

        form = QFormLayout()
        for key in COLOR_KEYS:
            button = QPushButton()
            button.setMinimumWidth(150)
            button.clicked.connect(lambda checked=False, token=key: self._choose_color(token))
            self._buttons[key] = button
            form.addRow(LABELS.get(key, key), button)
        root.addLayout(form)

        self.contrast_label = QLabel()
        self.contrast_label.setWordWrap(True)
        root.addWidget(self.contrast_label)

        actions = QHBoxLayout()
        import_btn = QPushButton("Импорт JSON")
        export_btn = QPushButton("Экспорт JSON")
        import_btn.clicked.connect(self._import_json)
        export_btn.clicked.connect(self._export_json)
        actions.addWidget(import_btn)
        actions.addWidget(export_btn)
        root.addLayout(actions)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._refresh()

    def _load_preset(self, name: str) -> None:
        if name in BUILTIN_PRESETS:
            self.theme_tokens = dict(BUILTIN_PRESETS[name])
            self._refresh(preview=True)

    def _choose_color(self, key: str) -> None:
        color = QColorDialog.getColor(QColor(self.theme_tokens[key]), self, LABELS.get(key, key))
        if color.isValid():
            self.theme_tokens[key] = color.name().lower()
            self._refresh(preview=True)

    def _refresh(self, preview: bool = False) -> None:
        for key, button in self._buttons.items():
            color = self.theme_tokens[key]
            button.setText(color.upper())
            button.setStyleSheet(
                f"background-color: {color}; color: "
                f"{'#ffffff' if QColor(color).lightness() < 135 else '#111111'};"
            )
        report = theme_contrast_report(self.theme_tokens)
        self.contrast_label.setText(
            "Контраст (WCAG): текст "
            f"{report['text']:.2f}:1, вторичный текст {report['muted']:.2f}:1, "
            f"текст на акценте {report['accent']:.2f}:1. "
            "Для обычного текста ориентир — 4.5:1."
        )
        if preview:
            self._preview_callback(dict(self.theme_tokens))

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт темы", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as file:
                self.theme_tokens = validate_theme(json.load(file))
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            QMessageBox.warning(self, "Не удалось импортировать тему", str(exc))
            return
        self._refresh(preview=True)

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт темы", "my-theme.json", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as file:
                json.dump(self.theme_tokens, file, ensure_ascii=False, indent=2)
        except OSError as exc:
            QMessageBox.warning(self, "Не удалось экспортировать тему", str(exc))
