"""Окно управления Twitch-ботом на PySide6.  Запуск: python gui.py

Ядро (bot_core.py) не меняется: окно работает с ним через BotRunner,
очередь логов bot_core.log_queue и функции чтения/записи .env.
"""

from __future__ import annotations

import os
import re
import sys
import html
import time
import queue
import asyncio
import logging
import subprocess
import tempfile
import zlib
import multiprocessing as mp
from collections import deque
from pathlib import Path
from string import Template
from urllib.parse import quote

try:
    from PySide6.QtCore import (
        QObject, QPointF, QRectF, QRunnable, QSettings, QThreadPool, QTimer, QUrl,
        QFileSystemWatcher, Qt, Signal,
    )
    from PySide6.QtGui import (
        QAction, QActionGroup, QColor, QCursor, QDesktopServices, QGuiApplication, QIcon,
        QKeySequence, QPainter, QPalette, QPen, QPixmap, QPolygonF, QTextBlockFormat,
        QTextCharFormat, QTextCursor,
    )
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
        QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
        QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QSystemTrayIcon, QTabWidget,
        QTextBrowser, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
    )
except ImportError:
    sys.exit("Не найден PySide6. Установите: pip install PySide6")

try:
    import bot_core
    _CORE_IMPORT_ERROR = None
except ImportError as _exc:  # не хватает библиотек - покажем понятное окно в main()
    bot_core = None
    _CORE_IMPORT_ERROR = _exc


APP_NAME = "Twitch Chat Recorder"
ORG_NAME = "TwitchChatRecorder"
MAX_LOG_LINES = 5000
URL_RE = re.compile(r"https?://\S+")
TIME_PREFIX_RE = re.compile(r"^(\d{2}:\d{2}:\d{2} )")
# Строки лога ядра, по которым окно узнаёт об активных файлах и их хэшах.
REC_START_RE = re.compile(r"Запись начата: (.+?)\s*$")
REC_DONE_RE = re.compile(
    r"(?:Запись остановлена|Автостоп записи \(эфир завершён\)|Запись закрыта при остановке): "
    r"(.+?) \| SHA256: ([0-9a-f]{64}) \| MD5: ([0-9a-f]{32})"
)

STATE_TEXT = {"running": "● Запущен", "stopping": "● Останавливается…", "stopped": "● Остановлен"}


# ==========================================
# ТЕМЫ
# ==========================================

THEMES = {
    "light": dict(
        bg="#f4f5f7", surface="#ffffff", surface_alt="#f0f1f4", border="#dcdfe4",
        border_strong="#c4c9d1", text="#1f2328", muted="#667085", accent="#7c3aed",
        accent_hover="#6d28d9", accent_text="#ffffff", accent_soft="#ede9fe",
        danger="#d92d20", danger_soft="#fee4e2", success="#12805c", success_soft="#dcfae6",
        warning="#b54708", warning_soft="#fef0c7", link="#6d28d9", selection="#c4b5fd",
        log_bg="#fbfbfc",
    ),
    "dark": dict(
        bg="#0e1014", surface="#16191f", surface_alt="#1d2129", border="#2a2f38",
        border_strong="#3a404b", text="#e4e7ec", muted="#98a2b3", accent="#9f7aea",
        accent_hover="#b794f4", accent_text="#0e1014", accent_soft="#2a2140",
        danger="#f97066", danger_soft="#3b1a1a", success="#47cd89", success_soft="#163626",
        warning="#fdb022", warning_soft="#3a2c10", link="#c4a7ff", selection="#4c3a7a",
        log_bg="#111318",
    ),
}

QSS = Template("""
QWidget { color: $text; }
QMainWindow { background: $bg; }
#Header { background: $surface; border-bottom: 1px solid $border; }
#AppTitle { font-size: 13pt; font-weight: 600; }
QLabel[muted="true"] { color: $muted; }
QFrame#Card { background: $surface; border: 1px solid $border; border-radius: 10px; }
QLabel#CardTitle { font-weight: 600; font-size: 10.5pt; }

QLineEdit, QSpinBox, QComboBox {
    background: $surface_alt; border: 1px solid $border; border-radius: 6px;
    padding: 5px 8px; selection-background-color: $selection;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid $accent; }
QLineEdit:disabled, QSpinBox:disabled { color: $muted; }
QLineEdit[invalid="true"] { border: 1px solid $danger; }
QSpinBox { padding-right: 24px; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border; width: 22px; border: none; background: transparent;
}
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 6px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 6px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $border; }
QSpinBox::up-arrow { image: url("$arrow_up"); width: 10px; height: 10px; }
QSpinBox::down-arrow { image: url("$arrow_down"); width: 10px; height: 10px; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 22px; border: none; }
QComboBox::down-arrow { image: url("$arrow_down"); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: $surface; border: 1px solid $border; outline: 0;
    selection-background-color: $accent_soft; selection-color: $text;
}

QPushButton, QToolButton {
    background: $surface_alt; border: 1px solid $border; border-radius: 6px; padding: 6px 12px;
}
QPushButton:hover, QToolButton:hover { border-color: $border_strong; background: $surface; }
QPushButton:disabled, QToolButton:disabled { color: $muted; background: $surface_alt; border-color: $border; }
QPushButton[kind="primary"] { background: $accent; color: $accent_text; border-color: $accent; font-weight: 600; }
QPushButton[kind="primary"]:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton[kind="danger"] { background: transparent; color: $danger; border-color: $danger; }
QPushButton[kind="danger"]:hover { background: $danger_soft; }
QPushButton[kind="primary"]:disabled, QPushButton[kind="danger"]:disabled {
    background: $surface_alt; color: $muted; border-color: $border;
}
QPushButton[dirty="true"] { border-color: $accent; color: $accent; font-weight: 600; }
QToolButton#ThemeButton { font-size: 12pt; padding: 3px 8px; }

QLabel[pill="true"] { border-radius: 11px; padding: 3px 10px; font-weight: 600; }
QLabel[state="running"] { background: $success_soft; color: $success; }
QLabel[state="stopping"] { background: $warning_soft; color: $warning; }
QLabel[state="stopped"] { background: $surface_alt; color: $muted; }
QLabel[state="rec"] { background: $danger_soft; color: $danger; }

QTabWidget::pane { border: 1px solid $border; border-radius: 10px; background: $surface; top: -1px; }
QTabBar::tab { background: transparent; padding: 7px 14px; border: none; color: $muted; margin-right: 2px; }
QTabBar::tab:selected { color: $text; border-bottom: 2px solid $accent; }
QTabBar::tab:hover { color: $text; }

QTextBrowser, QTreeWidget {
    background: $log_bg; border: 1px solid $border; border-radius: 8px;
    selection-background-color: $selection; selection-color: $text;
}
QTextBrowser {
    font-family: "Cascadia Mono", "Consolas", "JetBrains Mono", "Menlo", "DejaVu Sans Mono", monospace;
}
QTextBrowser#ChatView {
    font-family: "Segoe UI", "Inter", "Noto Sans", "Helvetica Neue", Arial, sans-serif; font-size: 10.5pt;
}
QPushButton#MenuButton { padding-right: 26px; }
QPushButton::menu-indicator {
    image: url("$arrow_down"); subcontrol-position: center right;
    width: 10px; height: 10px; subcontrol-origin: border; right: 9px;
}
QTreeWidget::item { padding: 4px 2px; }
QHeaderView::section {
    background: $surface_alt; color: $muted; border: none;
    border-bottom: 1px solid $border; padding: 6px 8px;
}

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $border_strong; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:horizontal { background: $border_strong; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QScrollArea { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
QMenuBar { background: $surface; }
QMenuBar::item { padding: 4px 10px; background: transparent; }
QMenuBar::item:selected { background: $surface_alt; border-radius: 4px; }
QMenu { background: $surface; border: 1px solid $border; padding: 4px; }
QMenu::item { padding: 6px 24px 6px 20px; border-radius: 4px; }
QMenu::item:selected { background: $accent_soft; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background: $border; margin: 4px 6px; }
QStatusBar { background: $surface; border-top: 1px solid $border; color: $muted; }
QToolTip { background: $surface; color: $text; border: 1px solid $border; padding: 4px; }
""")


def arrow_images(color: str) -> dict:
    """QSS не умеет рисовать стрелки сам, поэтому кладём крошечные SVG во временную папку."""
    folder = Path(tempfile.gettempdir()) / "twitch_chat_recorder_qss"
    result = {}
    try:
        folder.mkdir(exist_ok=True)
        for name, points in (("up", "2,7.5 6,3.5 10,7.5"), ("down", "2,4.5 6,8.5 10,4.5")):
            path = folder / f"{name}_{color.lstrip('#')}.svg"
            if not path.exists():
                path.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
                    f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.6" '
                    'stroke-linecap="round" stroke-linejoin="round"/></svg>',
                    encoding="utf-8",
                )
            result[f"arrow_{name}"] = path.as_posix()
    except OSError:
        result = {"arrow_up": "", "arrow_down": ""}
    return result


def make_palette(t: dict) -> QPalette:
    """Палитра для Fusion: по ней рисуются диалоги, галочки и всё, что не покрыто QSS."""
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: t["bg"], QPalette.ColorRole.WindowText: t["text"],
        QPalette.ColorRole.Base: t["surface_alt"], QPalette.ColorRole.AlternateBase: t["surface"],
        QPalette.ColorRole.Text: t["text"], QPalette.ColorRole.Button: t["surface_alt"],
        QPalette.ColorRole.ButtonText: t["text"], QPalette.ColorRole.Highlight: t["accent"],
        QPalette.ColorRole.HighlightedText: t["accent_text"], QPalette.ColorRole.ToolTipBase: t["surface"],
        QPalette.ColorRole.ToolTipText: t["text"], QPalette.ColorRole.PlaceholderText: t["muted"],
        QPalette.ColorRole.Link: t["link"], QPalette.ColorRole.BrightText: t["danger"],
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["muted"]))
    return p


def palette_is_dark(palette: QPalette) -> bool:
    return palette.color(QPalette.ColorRole.Window).lightness() < 128


def system_is_dark(fallback: bool) -> bool:
    """Тема ОС: Qt 6.5+ отдаёт её напрямую, на старых версиях - по исходной палитре."""
    hints = QGuiApplication.styleHints()
    getter = getattr(hints, "colorScheme", None)
    if getter is not None:
        scheme = getter()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    return fallback


def repolish(widget: QWidget) -> None:
    """Перечитать QSS после смены динамического свойства (kind/state/invalid...)."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def make_app_icon(rec: bool = False) -> QIcon:
    """Иконка рисуется кодом, чтобы не таскать файлы рядом со скриптом."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#9146ff"))
    p.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(13, 15, 38, 25), 6, 6)
    p.drawPolygon(QPolygonF([QPointF(21, 38), QPointF(21, 49), QPointF(32, 38)]))
    p.setBrush(QColor("#9146ff"))
    for x in (23, 32, 41):
        p.drawEllipse(QPointF(x, 27.5), 2.8, 2.8)
    if rec:
        p.setPen(QPen(QColor("#ffffff"), 3))
        p.setBrush(QColor("#ef4444"))
        p.drawEllipse(QPointF(50, 14), 10, 10)
    p.end()
    return QIcon(pm)


# ==========================================
# ФОНОВЫЕ ЗАДАЧИ (хэши, поиск ID)
# ==========================================

class _WorkerSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, fn, *args):
        super().__init__()
        self.setAutoDelete(False)  # временем жизни управляет Python (см. _ACTIVE_WORKERS)
        self.fn, self.args = fn, args
        self.signals = _WorkerSignals()

    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception as exc:
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result)


_ACTIVE_WORKERS: set = set()


def run_in_thread(fn, *args, on_done=None, on_fail=None) -> None:
    worker = Worker(fn, *args)
    _ACTIVE_WORKERS.add(worker)
    if on_done:
        worker.signals.done.connect(on_done)
    if on_fail:
        worker.signals.failed.connect(on_fail)
    worker.signals.done.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    worker.signals.failed.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    QThreadPool.globalInstance().start(worker)


def lookup_logins(client_id: str, client_secret: str, logins: list) -> dict:
    return asyncio.run(bot_core.resolve_logins_to_ids(client_id, client_secret, logins))


# ==========================================
# ВСПОМОГАТЕЛЬНОЕ
# ==========================================

def human_size(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def path_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def open_path(path) -> bool:
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal_in_explorer(path: Path) -> None:
    """Открывает папку и, где это умеет ОС, выделяет в ней файл."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{path}"')
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)])
            return
    except OSError:
        pass
    open_path(path.parent)


def muted_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("muted", True)
    label.setWordWrap(True)
    return label


def make_card(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 12, 14, 14)
    layout.setSpacing(10)
    caption = QLabel(title)
    caption.setObjectName("CardTitle")
    layout.addWidget(caption)
    return card, layout


def make_form() -> QFormLayout:
    form = QFormLayout()
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(8)
    return form


# ==========================================
# ПАНЕЛЬ ЛОГА
# ==========================================

class LogPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: deque = deque(maxlen=MAX_LOG_LINES)
        self._warn = self._err = 0
        self._t = THEMES["light"]

        self.search = QLineEdit(placeholderText="Поиск по логу  (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.level = QComboBox()
        self.level.addItems(["Все сообщения", "Предупреждения и ошибки", "Только ошибки"])
        self.autoscroll = QCheckBox("Автопрокрутка")
        self.autoscroll.setChecked(True)
        copy_btn = QPushButton("Копировать")
        save_btn = QPushButton("Сохранить…")
        self.clear_btn = QPushButton("Очистить")

        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.level)
        top.addWidget(self.autoscroll)

        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setUndoRedoEnabled(False)
        self.view.document().setMaximumBlockCount(MAX_LOG_LINES)
        self.view.anchorClicked.connect(QDesktopServices.openUrl)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._context_menu)

        self.counter = muted_label()
        self.counter.setWordWrap(False)
        bottom = QHBoxLayout()
        bottom.addWidget(self.counter, 1)
        for b in (copy_btn, save_btn, self.clear_btn):
            bottom.addWidget(b)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addLayout(top)
        layout.addWidget(self.view, 1)
        layout.addLayout(bottom)

        self._search_timer = QTimer(self, singleShot=True, interval=200)
        self._search_timer.timeout.connect(self.rerender)
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        self.level.currentIndexChanged.connect(lambda *_: self.rerender())
        copy_btn.clicked.connect(self.copy_visible)
        save_btn.clicked.connect(self.save_to_file)
        self.clear_btn.clicked.connect(self.clear)
        self._update_counter()

    # ---- данные ----

    def append(self, level: int, text: str) -> None:
        self._entries.append((level, text))
        if level >= logging.ERROR:
            self._err += 1
        elif level >= logging.WARNING:
            self._warn += 1
        self._update_counter()
        if not self._matches(level, text):
            return

        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        doc = self.view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not doc.isEmpty():
            cursor.insertBlock(QTextBlockFormat(), QTextCharFormat())
        cursor.insertHtml(self._line_html(level, text))
        if self.autoscroll.isChecked() and at_bottom:
            bar.setValue(bar.maximum())

    def clear(self) -> None:
        self._entries.clear()
        self._warn = self._err = 0
        self.view.clear()
        self._update_counter()

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        self.rerender()

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    # ---- отображение ----

    def _matches(self, level: int, text: str) -> bool:
        threshold = (0, logging.WARNING, logging.ERROR)[self.level.currentIndex()]
        if level < threshold:
            return False
        needle = self.search.text().strip().lower()
        return not needle or needle in text.lower()

    def _line_html(self, level: int, text: str) -> str:
        t = self._t
        color = t["danger"] if level >= logging.ERROR else t["warning"] if level >= logging.WARNING else t["text"]
        prefix = ""
        match = TIME_PREFIX_RE.match(text)
        if match:  # время делаем приглушённым, чтобы глаз цеплялся за сообщение
            prefix = f'<span style="color:{t["muted"]}">{match.group(1)}</span>'
            text = text[match.end():]
        parts, pos = [], 0
        for m in URL_RE.finditer(text):
            url = m.group().rstrip(".,;)")
            parts.append(html.escape(text[pos:m.start()]))
            parts.append(
                f'<a href="{html.escape(url, quote=True)}" '
                f'style="color:{t["link"]}">{html.escape(url)}</a>'
            )
            pos = m.start() + len(url)
        parts.append(html.escape(text[pos:]))
        body = "".join(parts).replace("\n", "<br>")  # трейсбеки многострочные
        weight = "font-weight:600;" if level >= logging.ERROR else ""
        return f'{prefix}<span style="color:{color};{weight}white-space:pre-wrap">{body}</span>'

    def rerender(self) -> None:
        rows = [
            f"<div>{self._line_html(level, text)}</div>"
            for level, text in self._entries
            if self._matches(level, text)
        ]
        self.view.setHtml("".join(rows))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _update_counter(self) -> None:
        text = f"Строк: {len(self._entries)}"
        if self._warn:
            text += f"   ·   предупреждений: {self._warn}"
        if self._err:
            text += f"   ·   ошибок: {self._err}"
        self.counter.setText(text)

    def _context_menu(self, pos) -> None:
        menu = self.view.createStandardContextMenu(pos)
        menu.addSeparator()
        menu.addAction("Очистить лог", self.clear)
        menu.exec(self.view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def copy_visible(self) -> None:
        QGuiApplication.clipboard().setText(self.view.toPlainText())

    def save_to_file(self) -> None:
        default = str(bot_core.BASE_DIR / time.strftime("bot_log_%Y-%m-%d_%H-%M.txt"))
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить лог", default, "Текст (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text("\n".join(text for _, text in self._entries) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить лог:\n{exc}")


# ==========================================
# ЧТЕНИЕ ЗАПИСИ ЧАТА
# ==========================================

# Строка файла записи: [ГГГГ-ММ-ДД ЧЧ:ММ:СС] ник: текст
CHAT_LINE_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\] ([^:]+?): ?(.*)$")
CHAT_TOKEN_RE = re.compile(r"(https?://\S+)|(@\w+)")
READER_MAX_LINES = 20000  # больше в окне не держим, чтобы чтение огромных логов не тормозило
READER_POLL_MS = 700


def nick_color(nick: str, dark: bool) -> str:
    """Постоянный цвет для ника (как в чате Twitch), подобранный под светлую/тёмную тему."""
    hue = zlib.crc32(nick.lower().encode("utf-8")) % 360
    return QColor.fromHsl(hue, 170 if dark else 200, 170 if dark else 92).name()


def open_with_dialog(parent: QWidget, path: Path) -> None:
    """«Открыть с помощью…»: на Windows системный выбор программы, на macOS/Linux - выбор файла программы."""
    try:
        if sys.platform == "win32":
            open_with = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenWith.exe"
            if open_with.exists():  # Windows 10/11
                subprocess.Popen([str(open_with), str(path)])
            else:
                subprocess.Popen(f"rundll32.exe shell32.dll,OpenAs_RunDLL {path}")
            return
        if sys.platform == "darwin":
            app, _ = QFileDialog.getOpenFileName(
                parent, "Открыть с помощью…", "/Applications", "Приложения (*.app);;Все файлы (*)"
            )
            if app:
                subprocess.Popen(["open", "-a", app, str(path)])
            return
        app, _ = QFileDialog.getOpenFileName(parent, "Открыть с помощью… (выберите программу)", "/usr/bin")
        if app:
            subprocess.Popen([app, str(path)])
    except OSError as exc:
        QMessageBox.critical(parent, "Ошибка", f"Не удалось открыть файл:\n{exc}")


class ChatReader(QWidget):
    """Просмотр записи чата с подсветкой и дочитыванием новых строк в реальном времени."""

    back_requested = Signal()
    detach_requested = Signal(object)
    attach_requested = Signal(object)
    title_changed = Signal(str)

    def __init__(self, is_active, detached: bool = False, parent=None):
        super().__init__(parent)
        self._is_active = is_active
        self._detached = detached
        self._t = THEMES["light"]
        self._path: Path | None = None
        self._offset = 0
        self._partial = b""
        self._lines: deque = deque(maxlen=READER_MAX_LINES)
        self._dropped = 0
        self._messages = 0
        self._nicks: set[str] = set()
        self._render_date: str | None = None
        self._placeholder = False
        self._missing = False
        self._last_update = ""
        self._files_sig = None

        self.back_btn = QPushButton("← Все записи")
        self.back_btn.setVisible(not detached)
        self.file_combo = QComboBox()
        self.file_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.file_combo.setMinimumContentsLength(18)
        self.live_pill = QLabel("● LIVE")
        self.live_pill.setProperty("pill", True)
        self.live_pill.setProperty("state", "rec")
        self.live_pill.setToolTip("В этот файл сейчас идёт запись")
        self.live_pill.hide()
        self.detach_btn = QPushButton("Во вкладку" if detached else "⧉  В отдельное окно")
        top = QHBoxLayout()
        top.addWidget(self.back_btn)
        top.addWidget(self.file_combo, 1)
        top.addWidget(self.live_pill)
        top.addWidget(self.detach_btn)

        self.filter = QLineEdit(placeholderText="Фильтр: ник или текст сообщения")
        self.filter.setClearButtonEnabled(True)
        self.live_chk = QCheckBox("Обновлять в реальном времени")
        self.live_chk.setChecked(True)
        row = QHBoxLayout()
        row.addWidget(self.filter, 1)
        row.addWidget(self.live_chk)

        self.view = QTextBrowser()
        self.view.setObjectName("ChatView")
        self.view.setOpenLinks(False)
        self.view.setUndoRedoEnabled(False)
        self.view.document().setMaximumBlockCount(READER_MAX_LINES + 500)
        self.view.anchorClicked.connect(QDesktopServices.openUrl)

        self.stats = muted_label()
        self.stats.setWordWrap(False)
        end_btn = QPushButton("↓ В конец")
        with_btn = QPushButton("Открыть с помощью…")
        bottom = QHBoxLayout()
        bottom.addWidget(self.stats, 1)
        bottom.addWidget(end_btn)
        bottom.addWidget(with_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addLayout(row)
        layout.addWidget(self.view, 1)
        layout.addLayout(bottom)

        self._timer = QTimer(self, interval=READER_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._filter_timer = QTimer(self, singleShot=True, interval=200)
        self._filter_timer.timeout.connect(self.rerender)

        self.back_btn.clicked.connect(lambda: self.back_requested.emit())
        self.detach_btn.clicked.connect(self._on_detach_clicked)
        self.file_combo.activated.connect(self._on_combo)
        self.filter.textChanged.connect(lambda *_: self._filter_timer.start())
        self.live_chk.toggled.connect(lambda on: on and self._poll())
        end_btn.clicked.connect(self._scroll_to_end)
        with_btn.clicked.connect(lambda: self._path and open_with_dialog(self, self._path))

    # ---- публичное ----

    @property
    def path(self) -> Path | None:
        return self._path

    def load(self, path) -> None:
        path = Path(path)
        self._path = path
        self._offset = 0
        self._partial = b""
        self._lines.clear()
        self._dropped = self._messages = 0
        self._nicks.clear()
        self._missing = False
        self._last_update = ""
        self.title_changed.emit(path.name)
        self._select_in_combo(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            self._missing = True
            self.view.setHtml(f'<span style="color:{self._t["danger"]}">Не удалось прочитать файл: '
                              f'{html.escape(str(exc))}</span>')
            self._placeholder = True
        else:
            self._offset = len(data)
            self._ingest(data)
            self.rerender()
        self._update_live()
        self._update_status()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._path = None

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        if self._path is not None:
            self.rerender()

    def set_files(self, paths: list) -> None:
        """Список записей для быстрого переключения (перестраивается, только если он поменялся)."""
        items = [(str(p), ("● " if self._is_active(p) else "") + p.name) for p in paths]
        if items == self._files_sig:
            return
        self._files_sig = items
        self.file_combo.blockSignals(True)
        self.file_combo.clear()
        for data, label in items:
            self.file_combo.addItem(label, data)
        self.file_combo.blockSignals(False)
        if self._path is not None:
            self._select_in_combo(self._path)

    # ---- чтение файла ----

    def _ingest(self, data: bytes) -> list:
        """Добавляет байты к буферу и возвращает новые полные строки (хвост без \\n ждёт следующего чтения)."""
        data = self._partial + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._partial = data
            return []
        self._partial = data[cut + 1:]
        lines = data[:cut].decode("utf-8", errors="replace").splitlines()
        for line in lines:
            if len(self._lines) == self._lines.maxlen:
                self._dropped += 1
            self._lines.append(line)
            m = CHAT_LINE_RE.match(line)
            if m:
                self._messages += 1
                self._nicks.add(m.group(3).lower())
        return lines

    def _poll(self) -> None:
        path = self._path
        if path is None:
            return
        self._update_live()
        if not self.live_chk.isChecked():
            return
        try:
            size = path.stat().st_size
        except OSError:
            if not self._missing:
                self._missing = True
                self._update_status()
            return
        if self._missing or size < self._offset:  # файл вернулся или был перезаписан - читаем заново
            self.load(path)
            return
        if size == self._offset:
            return
        try:
            with open(path, "rb") as f:
                f.seek(self._offset)
                data = f.read(size - self._offset)
        except OSError:
            return
        self._offset += len(data)
        new_lines = self._ingest(data)
        if new_lines:
            self._last_update = time.strftime("%H:%M:%S")
            self._append_lines(new_lines)
            self._update_status()

    # ---- отображение ----

    def _matches(self, line: str) -> bool:
        needle = self.filter.text().strip().lower()
        return not needle or needle in line.lower()

    def _message_html(self, msg: str) -> str:
        t = self._t
        parts, pos = [], 0
        for m in CHAT_TOKEN_RE.finditer(msg):
            parts.append(html.escape(msg[pos:m.start()]))
            if m.group(1):
                url = m.group(1).rstrip(".,;:!?)")
                parts.append(f'<a href="{html.escape(url, quote=True)}" style="color:{t["link"]}">'
                             f'{html.escape(url)}</a>')
                pos = m.start() + len(url)
            else:
                parts.append(f'<span style="color:{t["accent"]};font-weight:600">{html.escape(m.group(2))}</span>')
                pos = m.end()
        parts.append(html.escape(msg[pos:]))
        color = t["accent"] if msg.startswith("!") else t["text"]  # команды бота выделяем
        return f'<span style="color:{color}">{"".join(parts)}</span>'

    def _render(self, line: str) -> list:
        """HTML для строки: [(html, по_центру)]. При смене даты добавляет разделитель."""
        t = self._t
        m = CHAT_LINE_RE.match(line)
        if not m:
            return [(f'<span style="color:{t["muted"]}">{html.escape(line)}</span>', False)]
        date, clock, nick, msg = m.groups()
        out = []
        if date != self._render_date:
            self._render_date = date
            out.append((f'<span style="color:{t["muted"]}">— {date} —</span>', True))
        color = nick_color(nick, self._t is THEMES["dark"])
        out.append((
            f'<span style="color:{t["muted"]}">{clock}</span>&nbsp;&nbsp;'
            f'<span style="color:{color};font-weight:600">{html.escape(nick)}</span>'
            f'<span style="color:{t["muted"]}">:</span> {self._message_html(msg)}',
            False,
        ))
        return out

    def rerender(self) -> None:
        self._render_date = None
        rows = []
        for line in self._lines:
            if self._matches(line):
                for chunk, center in self._render(line):
                    rows.append(f'<p align="center" style="margin:6px 0">{chunk}</p>' if center
                                else f"<div>{chunk}</div>")
        self._placeholder = not rows
        if not rows:
            text = "Ничего не найдено." if self.filter.text().strip() else \
                "Сообщений пока нет - новые появятся здесь автоматически."
            rows = [f'<p align="center" style="color:{self._t["muted"]};margin:24px 0">{text}</p>']
        self.view.setHtml("".join(rows))
        self._scroll_to_end()

    def _append_lines(self, lines: list) -> None:
        if self._placeholder:
            self.view.clear()
            self._placeholder = False
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        doc = self.view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for line in lines:
            if not self._matches(line):
                continue
            for chunk, center in self._render(line):
                fmt = QTextBlockFormat()
                if center:
                    fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                    fmt.setTopMargin(6)
                    fmt.setBottomMargin(6)
                if doc.isEmpty():
                    cursor.setBlockFormat(fmt)
                else:
                    cursor.insertBlock(fmt, QTextCharFormat())
                cursor.insertHtml(chunk)
        if at_bottom:  # следим за чатом, только если пользователь не листает историю
            bar.setValue(bar.maximum())

    def _scroll_to_end(self) -> None:
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _update_live(self) -> None:
        active = self._path is not None and self._is_active(self._path)
        self.live_pill.setVisible(active and self.live_chk.isChecked())

    def _update_status(self) -> None:
        if self._missing:
            self.stats.setText("Файл удалён или недоступен")
            return
        text = f"Сообщений: {self._messages}  ·  чатеров: {len(self._nicks)}"
        if self._dropped:
            text += f"  ·  показаны последние {READER_MAX_LINES} строк"
        if self._last_update:
            text += f"  ·  обновлено в {self._last_update}"
        self.stats.setText(text)

    def _select_in_combo(self, path: Path) -> None:
        idx = self.file_combo.findData(str(path))
        if idx < 0:
            self.file_combo.addItem(path.name, str(path))
            idx = self.file_combo.count() - 1
        self.file_combo.setCurrentIndex(idx)

    def _on_combo(self, index: int) -> None:
        data = self.file_combo.itemData(index)
        if data and Path(data) != self._path:
            self.load(data)

    def _on_detach_clicked(self) -> None:
        if self._path is None:
            return
        (self.attach_requested if self._detached else self.detach_requested).emit(self._path)


class ChatReaderWindow(QWidget):
    """Отдельное окно для чтения записи (можно держать рядом со стримом)."""

    closed = Signal()

    def __init__(self, is_active):
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowIcon(make_app_icon())
        self.resize(760, 680)
        self.reader = ChatReader(is_active, detached=True)
        self.reader.title_changed.connect(lambda name: self.setWindowTitle(f"{name} - чтение чата"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.reader)

    def closeEvent(self, event) -> None:
        self.reader.stop()
        self.closed.emit()
        super().closeEvent(event)


# ==========================================
# ПАНЕЛЬ ЗАПИСЕЙ
# ==========================================

class RecordingsPanel(QWidget):
    message = Signal(str)
    show_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dir: Path | None = None
        self._active: set[str] = set()
        self._hashes: dict[str, tuple[str, str]] = {}
        self._all_files: list[Path] = []
        self._windows: list[ChatReaderWindow] = []
        self._t = THEMES["light"]

        # ---- страница списка ----
        self.filter = QLineEdit(placeholderText="Фильтр по имени файла")
        self.filter.setClearButtonEnabled(True)
        refresh_btn = QPushButton("Обновить")
        folder_btn = QPushButton("Открыть папку")
        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        top.addWidget(refresh_btn)
        top.addWidget(folder_btn)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Файл", "Размер", "Изменён", "SHA256"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda *_: self.open_menu.exec(QCursor.pos()))
        self.tree.itemSelectionChanged.connect(self._update_buttons)

        # Выбор способа открытия: читать в программе или отдать другому приложению.
        self.open_menu = QMenu(self)
        self.open_menu.addAction("Прочитать", self.read_selected)
        self.open_menu.addAction("Прочитать в отдельном окне", self.read_selected_in_window)
        self.open_menu.addSeparator()
        self.open_menu.addAction("Открыть с помощью…", self.open_with_selected)

        self.summary = muted_label()
        self.summary.setWordWrap(False)
        self.open_btn = QPushButton("Открыть")
        self.open_btn.setObjectName("MenuButton")
        self.open_btn.setMenu(self.open_menu)
        self.reveal_btn = QPushButton("Показать в папке")
        self.hash_btn = QPushButton("Посчитать хэши")
        self.delete_btn = QPushButton("Удалить")
        self.delete_btn.setProperty("kind", "danger")
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addSpacing(8)
        for b in (self.open_btn, self.reveal_btn, self.hash_btn, self.delete_btn):
            bottom.addWidget(b)
        self.summary.setMinimumWidth(0)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        list_page = QWidget()
        list_lay = QVBoxLayout(list_page)
        list_lay.setContentsMargins(0, 0, 0, 0)
        list_lay.addLayout(top)
        list_lay.addWidget(self.tree, 1)
        list_lay.addLayout(bottom)

        # ---- страница чтения ----
        self.reader = ChatReader(self.is_active)
        self.reader.back_requested.connect(self.show_list)
        self.reader.detach_requested.connect(self._detach)

        self.stack = QStackedWidget()
        self.stack.addWidget(list_page)
        self.stack.addWidget(self.reader)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addWidget(self.stack)

        self.watcher = QFileSystemWatcher(self)
        self._debounce = QTimer(self, singleShot=True, interval=400)
        self._debounce.timeout.connect(self.refresh)
        self.watcher.directoryChanged.connect(lambda *_: self._debounce.start())
        # Размер активного файла растёт без событий папки - обновляем по таймеру.
        self._live_timer = QTimer(self, interval=4000)
        self._live_timer.timeout.connect(lambda: self._active and self.refresh())
        self._live_timer.start()

        self.filter.textChanged.connect(lambda *_: self.refresh())
        refresh_btn.clicked.connect(lambda: self.refresh())
        folder_btn.clicked.connect(self.open_folder)
        self.reveal_btn.clicked.connect(self.reveal_selected)
        self.hash_btn.clicked.connect(self.compute_hashes)
        self.delete_btn.clicked.connect(self.delete_selected)
        self._update_buttons()

    # ---- состояние ----

    def is_active(self, path) -> bool:
        return path_key(path) in self._active

    def set_tokens(self, tokens: dict) -> None:
        self._t = tokens
        self.reader.set_tokens(tokens)
        for window in self._windows:
            window.reader.set_tokens(tokens)
        self.refresh()

    def set_dir(self, path: Path) -> None:
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self._dir = path
        self.refresh()

    def mark_active(self, path: Path) -> None:
        self._active.add(path_key(path))
        self.refresh()

    def mark_finished(self, path: Path, sha256: str, md5: str) -> None:
        key = path_key(path)
        self._active.discard(key)
        self._hashes[key] = (sha256, md5)
        self.refresh()

    def clear_active(self) -> None:
        if self._active:
            self._active.clear()
            self.refresh()

    # ---- чтение ----

    def read_path(self, path: Path) -> None:
        self.reader.set_files(self._all_files)
        self.reader.load(path)
        self.stack.setCurrentWidget(self.reader)

    def show_list(self) -> None:
        self.reader.stop()
        self.stack.setCurrentIndex(0)
        self.refresh()

    def open_window(self, path: Path) -> None:
        window = ChatReaderWindow(self.is_active)
        window.reader.set_tokens(self._t)
        window.reader.set_files(self._all_files)
        window.reader.load(path)
        window.reader.attach_requested.connect(lambda p, w=window: self._attach(w, p))
        window.closed.connect(lambda w=window: w in self._windows and self._windows.remove(w))
        self._windows.append(window)
        window.show()

    def close_windows(self) -> None:
        for window in list(self._windows):
            window.close()

    def _detach(self, path: Path) -> None:
        self.show_list()
        self.open_window(path)

    def _attach(self, window: ChatReaderWindow, path: Path) -> None:
        window.close()
        self.read_path(path)
        self.show_requested.emit()

    def read_selected(self) -> None:
        path = self.selected_path()
        if path:
            self.read_path(path)

    def read_selected_in_window(self) -> None:
        path = self.selected_path()
        if path:
            self.open_window(path)

    def open_with_selected(self) -> None:
        path = self.selected_path()
        if path:
            open_with_dialog(self, path)

    # ---- список ----

    def selected_path(self) -> Path | None:
        items = self.tree.selectedItems()
        return Path(items[0].data(0, Qt.ItemDataRole.UserRole)) if items else None

    def refresh(self) -> None:
        selected = self.selected_path()
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        try:
            if self._dir is None or not self._dir.is_dir():
                self._all_files = []
                self.summary.setText("Папка записей пока не создана - она появится с первой записью.")
                return
            if not self.watcher.directories():
                self.watcher.addPath(str(self._dir))

            files = []
            for item in self._dir.glob("*.txt"):
                try:
                    st = item.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, item))
            files.sort(key=lambda f: f[0], reverse=True)
            self._all_files = [f[2] for f in files]

            needle = self.filter.text().strip().lower()
            if needle:
                files = [f for f in files if needle in f[2].name.lower()]

            danger = QColor(self._t["danger"])
            restore = None
            for mtime, size, path in files[:2000]:
                key = path_key(path)
                active = key in self._active
                sha = self._hashes.get(key, ("", ""))[0]
                item = QTreeWidgetItem([
                    ("● " if active else "") + path.name,
                    human_size(size),
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
                    (sha[:16] + "…") if sha else "",
                ])
                item.setData(0, Qt.ItemDataRole.UserRole, str(path))
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if sha:
                    item.setToolTip(3, sha)
                if active:
                    item.setForeground(0, danger)
                    item.setToolTip(0, "Идёт запись")
                self.tree.addTopLevelItem(item)
                if selected is not None and path_key(selected) == key:
                    restore = item

            total = sum(f[1] for f in files)
            text = f"Файлов: {len(files)}  ·  {human_size(total)}"
            if self._active:
                text += f"  ·  REC: {len(self._active)}"
            self.summary.setText(text)
            self.summary.setToolTip(text)
            if restore is not None:
                self.tree.setCurrentItem(restore)
        finally:
            self.tree.setUpdatesEnabled(True)
            self._update_buttons()
            self.reader.set_files(self._all_files)
            for window in self._windows:
                window.reader.set_files(self._all_files)

    def _update_buttons(self) -> None:
        path = self.selected_path()
        has = path is not None
        active = has and path_key(path) in self._active
        self.open_btn.setEnabled(has)
        self.reveal_btn.setEnabled(has)
        self.hash_btn.setEnabled(has and not active)
        self.delete_btn.setEnabled(has and not active)

    # ---- действия ----

    def open_folder(self) -> None:
        if self._dir is None:
            return
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось создать папку:\n{self._dir}\n\n{exc}")
            return
        self.refresh()
        if not open_path(self._dir):
            QMessageBox.warning(self, "Ошибка", f"Не удалось открыть папку:\n{self._dir}")

    def reveal_selected(self) -> None:
        path = self.selected_path()
        if path:
            reveal_in_explorer(path)

    def copy_path(self) -> None:
        path = self.selected_path()
        if path:
            QGuiApplication.clipboard().setText(str(path))
            self.message.emit("Путь скопирован")

    def compute_hashes(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        self.hash_btn.setEnabled(False)
        self.message.emit(f"Считаю хэши {path.name}…")
        run_in_thread(
            bot_core.file_hashes, path,
            on_done=lambda res, p=path: self._hashes_ready(p, res),
            on_fail=lambda err, p=path: self._hashes_failed(p, err),
        )

    def _hashes_ready(self, path: Path, result) -> None:
        sha256, md5 = result
        self._hashes[path_key(path)] = (sha256, md5)
        self.refresh()
        QGuiApplication.clipboard().setText(f"{path.name}\nSHA256: {sha256}\nMD5: {md5}")
        box = QMessageBox(QMessageBox.Icon.Information, "Хэши файла",
                          f"<b>{html.escape(path.name)}</b><br><br>SHA256:<br><code>{sha256}</code>"
                          f"<br><br>MD5:<br><code>{md5}</code><br><br>Скопировано в буфер обмена.",
                          parent=self)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.exec()

    def _hashes_failed(self, path: Path, error: str) -> None:
        self._update_buttons()
        QMessageBox.critical(self, "Ошибка", f"Не удалось посчитать хэши {path.name}:\n{error}")

    def delete_selected(self) -> None:
        path = self.selected_path()
        if path is None or path_key(path) in self._active:
            return
        answer = QMessageBox.question(
            self, "Удалить запись",
            f"Удалить файл без возможности восстановления?\n\n{path.name}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            path.unlink()
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось удалить файл:\n{exc}")
            return
        self._hashes.pop(path_key(path), None)
        self.message.emit(f"Удалён: {path.name}")
        self.refresh()

    def _context_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        path = self.selected_path()
        key = path_key(path)
        active = key in self._active
        menu = QMenu(self)
        menu.addAction("Прочитать", self.read_selected)
        menu.addAction("Прочитать в отдельном окне", self.read_selected_in_window)
        menu.addAction("Открыть с помощью…", self.open_with_selected)
        menu.addSeparator()
        menu.addAction("Показать в папке", self.reveal_selected)
        menu.addAction("Копировать путь", self.copy_path)
        if key in self._hashes:
            sha = self._hashes[key][0]
            menu.addAction("Копировать SHA256", lambda: QGuiApplication.clipboard().setText(sha))
        menu.addSeparator()
        menu.addAction("Посчитать хэши", self.compute_hashes).setEnabled(not active)
        menu.addAction("Удалить…", self.delete_selected).setEnabled(not active)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()


# ==========================================
# ГЛАВНОЕ ОКНО
# ==========================================

class MainWindow(QMainWindow):
    def __init__(self, system_dark_fallback: bool):
        super().__init__()
        self.qs = QSettings(ORG_NAME, "gui")
        self.runner = bot_core.BotRunner()
        self._system_dark_fallback = system_dark_fallback
        self._theme_mode = str(self.qs.value("theme", "system"))
        self._tokens = THEMES["light"]
        self._icon_idle = make_app_icon()
        self._icon_rec = make_app_icon(rec=True)

        self._last_state: str | None = None
        self._last_rec = 0
        self._started_at: float | None = None
        self._stop_requested = False
        self._closing = False
        self._close_deadline = 0.0
        self._quit_requested = False
        self._force_exit = False
        self._tray_hint_shown = False
        self._loading = False
        self._dirty = False

        self.setWindowIcon(self._icon_idle)
        self.resize(1120, 760)
        self.setMinimumSize(880, 580)

        self._build_ui()
        self._build_menu()
        self._build_tray()
        self._load_form()
        self.apply_theme()
        self._restore_window_state()

        self._log_timer = QTimer(self, interval=100)
        self._log_timer.timeout.connect(self._drain_logs)
        self._log_timer.start()
        self._status_timer = QTimer(self, interval=300)
        self._status_timer.timeout.connect(self._poll_status)
        self._status_timer.start()
        self._poll_status()

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda *_: self._theme_mode == "system" and self.apply_theme())

        if not bot_core.ENV_PATH.exists():
            bot_core._gui_log(
                logging.INFO,
                f"Файл .env не найден. Заполните настройки слева и нажмите «Сохранить» ({bot_core.ENV_PATH}).",
            )

    # ---------- построение интерфейса ----------

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(12)
        splitter.addWidget(self._build_settings_panel())

        self.tabs = QTabWidget()
        self.log_panel = LogPanel()
        self.rec_panel = RecordingsPanel()
        self.rec_panel.message.connect(lambda msg: self.statusBar().showMessage(msg, 4000))
        self.rec_panel.show_requested.connect(lambda: (self.tabs.setCurrentWidget(self.rec_panel), self._show_window()))
        self.tabs.addTab(self.log_panel, "Лог")
        self.tabs.addTab(self.rec_panel, "Записи чата")
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 720])
        self.splitter = splitter

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(12, 12, 12, 12)
        body_layout.addWidget(splitter)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        env_label = muted_label(f".env: {bot_core.ENV_PATH}")
        env_label.setWordWrap(False)
        self.statusBar().addPermanentWidget(env_label)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        h = QHBoxLayout(header)
        h.setContentsMargins(16, 10, 12, 10)
        h.setSpacing(10)

        logo = QLabel()
        logo.setPixmap(self._icon_idle.pixmap(30, 30))
        self.header_logo = logo
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        h.addWidget(logo)
        h.addWidget(title)
        h.addWidget(muted_label("запись чата, !rec и !up"))
        h.addStretch(1)

        self.state_pill = QLabel()
        self.state_pill.setProperty("pill", True)
        self.rec_pill = QLabel()
        self.rec_pill.setProperty("pill", True)
        self.rec_pill.setProperty("state", "rec")
        self.rec_pill.hide()
        self.uptime_label = muted_label()
        self.uptime_label.setWordWrap(False)
        for w in (self.state_pill, self.rec_pill, self.uptime_label):
            h.addWidget(w)

        self.theme_btn = QToolButton()
        self.theme_btn.setObjectName("ThemeButton")
        self.theme_btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.theme_btn.clicked.connect(self.toggle_theme)
        h.addSpacing(6)
        h.addWidget(self.theme_btn)
        return header

    def _build_settings_panel(self) -> QWidget:
        self.edits: dict[str, QLineEdit] = {}
        self.spins: dict[str, QSpinBox] = {}
        self._inputs: list[QWidget] = []

        def line(key, placeholder="", secret=False):
            edit = QLineEdit(placeholderText=placeholder)
            if secret:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.textChanged.connect(self._on_field_changed)
            edit.textChanged.connect(lambda *_, e=edit: self._set_invalid(e, False))
            self.edits[key] = edit
            self._inputs.append(edit)
            return edit

        def spin(key, lo, hi, suffix, special=None):
            box = QSpinBox()
            box.setRange(lo, hi)
            box.setSuffix(suffix)
            if special:
                box.setSpecialValueText(special)
            box.setMinimumWidth(140)
            box.valueChanged.connect(self._on_field_changed)
            self.spins[key] = box
            self._inputs.append(box)
            return box

        def with_button(widget, button):
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            lay.addWidget(widget, 1)
            lay.addWidget(button)
            return row

        # --- приложение Twitch ---
        app_card, app_lay = make_card("Приложение Twitch")
        form = make_form()
        form.addRow("Client ID", line("TWITCH_CLIENT_ID", "из dev.twitch.tv/console"))
        secret = line("TWITCH_CLIENT_SECRET", "обязателен", secret=True)
        eye = QToolButton(text="Показать", checkable=True)
        eye.toggled.connect(lambda on: (
            secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
            eye.setText("Скрыть" if on else "Показать"),
        ))
        form.addRow("Client Secret", with_button(secret, eye))
        form.addRow("OAuth-адрес", line("TWITCH_AUTH_BASE", "http://localhost:4343/oauth"))
        app_lay.addLayout(form)

        # --- аккаунты ---
        acc_card, acc_lay = make_card("Аккаунты")
        form = make_form()
        form.addRow("Бот", line("TWITCH_BOT_ID", "логин или числовой ID"))
        form.addRow("Владелец канала", line("TWITCH_OWNER_ID", "логин или числовой ID"))
        acc_lay.addLayout(form)
        self.auto_ids_chk = QCheckBox("Сохранять найденные по нику ID в .env")
        self.auto_ids_chk.toggled.connect(self._on_field_changed)
        self._inputs.append(self.auto_ids_chk)
        acc_lay.addWidget(self.auto_ids_chk)
        self.lookup_btn = QPushButton("Проверить ники на Twitch")
        self.lookup_btn.clicked.connect(self._on_lookup)
        self._inputs.append(self.lookup_btn)
        self.lookup_result = muted_label()
        self.lookup_result.setTextFormat(Qt.TextFormat.RichText)
        self.lookup_result.hide()
        acc_lay.addWidget(self.lookup_btn)
        acc_lay.addWidget(self.lookup_result)

        # --- запись ---
        rec_card, rec_lay = make_card("Запись чата")
        form = make_form()
        rec_dir = line("TWITCH_RECORDINGS_DIR", "chat_logs")
        rec_dir.editingFinished.connect(lambda: self.rec_panel.set_dir(self._recordings_dir()))
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self._on_browse_dir)
        self._inputs.append(browse)
        form.addRow("Папка", with_button(rec_dir, browse))
        form.addRow("Опрос эфира", spin("TWITCH_STREAM_POLL_SEC", 10, 3600, " сек"))
        form.addRow("Хранить логи", spin("TWITCH_MAX_LOG_AGE_DAYS", 0, 3650, " дн.", special="всегда"))
        rec_lay.addLayout(form)
        self.auto_rec_chk = QCheckBox("Автозапись: старт и стоп вместе с эфиром")
        self.auto_rec_chk.toggled.connect(self._on_field_changed)
        self._inputs.append(self.auto_rec_chk)
        rec_lay.addWidget(self.auto_rec_chk)

        # --- авторизация ---
        auth_card, auth_lay = make_card("Авторизация")
        auth_lay.addWidget(muted_label(
            "Кнопки работают, пока бот запущен: вход идёт через его локальный сервер. "
            "В OAuth Redirect URLs приложения должен быть адрес «OAuth-адрес/callback»."
        ))
        row = QHBoxLayout()
        self.auth_bot_btn = QPushButton("Войти как бот")
        self.auth_owner_btn = QPushButton("Войти как владелец")
        self.auth_bot_btn.clicked.connect(lambda: self._open_auth(bot_core.BOT_SCOPES))
        self.auth_owner_btn.clicked.connect(lambda: self._open_auth(bot_core.OWNER_SCOPES))
        row.addWidget(self.auth_bot_btn)
        row.addWidget(self.auth_owner_btn)
        auth_lay.addLayout(row)

        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 6, 0)
        inner_lay.setSpacing(12)
        for card in (app_card, acc_card, rec_card, auth_card):
            inner_lay.addWidget(card)
        inner_lay.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(inner)

        # --- кнопки действий (всегда видны внизу) ---
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.clicked.connect(self._on_save)
        self._inputs.append(self.save_btn)
        self.start_btn = QPushButton("▶  Запустить")
        self.start_btn.setProperty("kind", "primary")
        self.start_btn.clicked.connect(self._on_start)
        self.stop_btn = QPushButton("■  Остановить")
        self.stop_btn.setProperty("kind", "danger")
        self.stop_btn.clicked.connect(self._on_stop)
        actions = QHBoxLayout()
        actions.addWidget(self.save_btn)
        actions.addStretch(1)
        actions.addWidget(self.start_btn)
        actions.addWidget(self.stop_btn)

        panel = QWidget()
        panel.setMinimumWidth(360)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(scroll, 1)
        lay.addLayout(actions)
        return panel

    def _build_menu(self) -> None:
        mb = self.menuBar()

        def action(menu, text, slot, shortcut=None, checkable=False):
            act = QAction(text, self, checkable=checkable)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(slot)
            menu.addAction(act)
            return act

        m = mb.addMenu("Файл")
        self.act_save = action(m, "Сохранить настройки", self._on_save, "Ctrl+S")
        self.act_reload = action(m, "Перечитать .env", self._reload_form, "Ctrl+R")
        m.addSeparator()
        action(m, "Открыть .env в редакторе", self._open_env)
        action(m, "Папка программы", lambda: open_path(bot_core.BASE_DIR))
        action(m, "Папка записей", self.rec_panel.open_folder)
        m.addSeparator()
        action(m, "Выход", self.quit_app, "Ctrl+Q")

        m = mb.addMenu("Бот")
        self.act_start = action(m, "Запустить", self._on_start, "F5")
        self.act_stop = action(m, "Остановить", self._on_stop, "Shift+F5")
        self.act_force = action(m, "Остановить принудительно", self._on_force_stop)
        m.addSeparator()
        self.act_auth_bot = action(m, "Авторизовать бота…", lambda: self._open_auth(bot_core.BOT_SCOPES))
        self.act_auth_owner = action(m, "Авторизовать владельца…", lambda: self._open_auth(bot_core.OWNER_SCOPES))

        m = mb.addMenu("Вид")
        theme_menu = m.addMenu("Тема")
        group = QActionGroup(self)
        self.theme_actions = {}
        for mode, text in (("light", "Светлая"), ("dark", "Тёмная"), ("system", "Как в системе")):
            act = action(theme_menu, text, lambda _=False, md=mode: self.set_theme_mode(md), checkable=True)
            group.addAction(act)
            self.theme_actions[mode] = act
        action(m, "Переключить тему", self.toggle_theme, "Ctrl+T")
        self.theme_btn.setMenu(theme_menu)
        m.addSeparator()
        self.act_tray = action(m, "Сворачивать в трей при закрытии", self._save_prefs, checkable=True)
        self.act_notify = action(m, "Уведомления в трее", self._save_prefs, checkable=True)
        m.addSeparator()
        action(m, "Поиск по логу", self._focus_log_search, "Ctrl+F")
        action(m, "Очистить лог", self.log_panel.clear, "Ctrl+L")

        m = mb.addMenu("Справка")
        action(m, "Twitch Developer Console", lambda: QDesktopServices.openUrl(QUrl("https://dev.twitch.tv/console/apps")))
        action(m, "О программе", self._about)

    def _build_tray(self) -> None:
        self.tray = None
        self.act_tray.setChecked(self.qs.value("tray_minimize", False, type=bool))
        self.act_notify.setChecked(self.qs.value("notify", True, type=bool))
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.act_tray.setChecked(False)
            self.act_tray.setEnabled(False)
            self.act_notify.setEnabled(False)
            return
        self.tray = QSystemTrayIcon(self._icon_idle, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu(self)
        menu.addAction("Показать окно", self._show_window)
        menu.addSeparator()
        menu.addAction(self.act_start)
        menu.addAction(self.act_stop)
        menu.addSeparator()
        menu.addAction("Выход", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        QApplication.instance().setQuitOnLastWindowClosed(False)

    # ---------- тема ----------

    def _effective_theme(self) -> str:
        if self._theme_mode in THEMES:
            return self._theme_mode
        return "dark" if system_is_dark(self._system_dark_fallback) else "light"

    def apply_theme(self) -> None:
        name = self._effective_theme()
        self._tokens = THEMES[name]
        app = QApplication.instance()
        app.setPalette(make_palette(self._tokens))
        app.setStyleSheet(QSS.substitute(self._tokens, **arrow_images(self._tokens["muted"])))
        self.log_panel.set_tokens(self._tokens)
        self.rec_panel.set_tokens(self._tokens)
        self.theme_btn.setText("☾" if name == "dark" else "☀")
        self.theme_btn.setToolTip("Переключить тему (Ctrl+T)")
        act = self.theme_actions.get(self._theme_mode)
        if act:
            act.setChecked(True)

    def set_theme_mode(self, mode: str) -> None:
        self._theme_mode = mode
        self.qs.setValue("theme", mode)
        self.apply_theme()

    def toggle_theme(self) -> None:
        self.set_theme_mode("light" if self._effective_theme() == "dark" else "dark")

    # ---------- форма / .env ----------

    def _load_form(self) -> None:
        self._loading = True
        try:
            values = bot_core.load_env_values()
            for key, edit in self.edits.items():
                val = values.get(key, "")
                # Если числовой ID ещё не заполнен, подставляем сохранённый логин
                if key == "TWITCH_BOT_ID" and not val:
                    val = values.get("TWITCH_BOT_LOGIN", "")
                elif key == "TWITCH_OWNER_ID" and not val:
                    val = values.get("TWITCH_OWNER_LOGIN", "")
                edit.setText(val)
            for key, box in self.spins.items():
                try:
                    box.setValue(int(values.get(key) or bot_core.ENV_DEFAULTS[key]))
                except ValueError:
                    box.setValue(int(bot_core.ENV_DEFAULTS[key]))
            self.auto_rec_chk.setChecked(bot_core.parse_bool(values.get("TWITCH_AUTO_RECORD", "false"), False))
            self.auto_ids_chk.setChecked(bot_core.parse_bool(values.get("TWITCH_AUTO_SAVE_IDS", "true"), True))
        finally:
            self._loading = False
        self._set_dirty(False)
        self.rec_panel.set_dir(self._recordings_dir())

    def _reload_form(self) -> None:
        if self._dirty and QMessageBox.question(
            self, "Перечитать .env", "Несохранённые изменения будут потеряны. Продолжить?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._load_form()
        self.statusBar().showMessage("Настройки перечитаны из .env", 3000)

    @staticmethod
    def _sync_identity(merged, stored, id_key, login_key) -> None:
        """Приводит пару ID/логин к согласованному виду по тому, что введено в поле."""
        value = merged.get(id_key, "").strip()
        if not value:
            # Поле очистили - забываем и старый логин, иначе бот молча вернулся бы к нему.
            merged[id_key] = ""
            merged[login_key] = ""
        elif value.isdigit():
            merged[id_key] = value
            if value != stored.get(id_key, ""):
                merged[login_key] = ""  # ID сменили, прежний логин к нему уже не относится
        else:
            merged[login_key] = bot_core.normalize_login(value)
            merged[id_key] = ""

    def _form_values(self) -> dict:
        merged = bot_core.load_env_values()  # чтобы не затереть поля, которых нет в окне
        stored = dict(merged)
        for key, edit in self.edits.items():
            merged[key] = edit.text().strip()
        for key, box in self.spins.items():
            merged[key] = str(box.value())
        self._sync_identity(merged, stored, "TWITCH_BOT_ID", "TWITCH_BOT_LOGIN")
        self._sync_identity(merged, stored, "TWITCH_OWNER_ID", "TWITCH_OWNER_LOGIN")
        merged["TWITCH_AUTO_RECORD"] = "true" if self.auto_rec_chk.isChecked() else "false"
        merged["TWITCH_AUTO_SAVE_IDS"] = "true" if self.auto_ids_chk.isChecked() else "false"
        return merged

    def _recordings_dir(self) -> Path:
        return bot_core.Settings.from_values(self._form_values()).recordings_dir

    def _on_field_changed(self, *_args) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        self.save_btn.setProperty("dirty", dirty)
        self.save_btn.setText("Сохранить •" if dirty else "Сохранить")
        repolish(self.save_btn)
        self._update_title()

    def _set_invalid(self, edit: QLineEdit, invalid: bool) -> None:
        if bool(edit.property("invalid")) != invalid:
            edit.setProperty("invalid", invalid)
            repolish(edit)

    def _highlight_missing(self, missing: list) -> None:
        for key in ("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET", "TWITCH_BOT_ID", "TWITCH_OWNER_ID"):
            self._set_invalid(self.edits[key], any(m.startswith(key) for m in missing))

    def _save_env(self, values: dict) -> bool:
        try:
            bot_core.save_env_values(values)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить .env:\n{exc}")
            return False
        self._set_dirty(False)
        return True

    def _on_save(self) -> None:
        if self.runner.state != "stopped":
            return
        if self._save_env(self._form_values()):
            self.statusBar().showMessage("Настройки сохранены", 4000)
            bot_core._gui_log(logging.INFO, f"Настройки сохранены: {bot_core.ENV_PATH}")
            self.rec_panel.set_dir(self._recordings_dir())

    def _on_browse_dir(self) -> None:
        current = self._recordings_dir()
        initial = str(current if current.is_dir() else bot_core.BASE_DIR)
        chosen = QFileDialog.getExistingDirectory(self, "Папка для логов чата", initial)
        if chosen:
            self.edits["TWITCH_RECORDINGS_DIR"].setText(chosen)
            self.rec_panel.set_dir(self._recordings_dir())

    def _open_env(self) -> None:
        if not bot_core.ENV_PATH.exists():
            QMessageBox.information(self, ".env", "Файла .env ещё нет - сначала сохраните настройки.")
            return
        if not open_path(bot_core.ENV_PATH):
            reveal_in_explorer(bot_core.ENV_PATH)

    # ---------- поиск ID по нику ----------

    def _on_lookup(self) -> None:
        values = self._form_values()
        cid, secret = values["TWITCH_CLIENT_ID"], values["TWITCH_CLIENT_SECRET"]
        if not cid or not secret:
            QMessageBox.information(self, "Проверка ников", "Для запроса к Twitch нужны Client ID и Client Secret.")
            return
        roles = [("Бот", self.edits["TWITCH_BOT_ID"].text().strip()),
                 ("Владелец", self.edits["TWITCH_OWNER_ID"].text().strip())]
        logins = [bot_core.normalize_login(v) for _, v in roles if v and not v.isdigit()]
        if not logins:
            self._show_lookup("В обоих полях уже числовые ID - проверять нечего.")
            return
        self.lookup_btn.setEnabled(False)
        self.lookup_btn.setText("Проверяю…")
        run_in_thread(
            lookup_logins, cid, secret, logins,
            on_done=lambda res, r=roles: self._lookup_done(r, res),
            on_fail=self._lookup_failed,
        )

    def _lookup_done(self, roles, result: dict) -> None:
        self._lookup_finished()
        t = self._tokens
        lines = []
        for role, value in roles:
            if not value:
                lines.append(f"{role}: <span style='color:{t['muted']}'>не указан</span>")
            elif value.isdigit():
                lines.append(f"{role}: ID {value}")
            else:
                login = bot_core.normalize_login(value)
                if login in result:
                    lines.append(f"{role}: {html.escape(login)} → ID {result[login]} "
                                 f"<span style='color:{t['success']}'>✓</span>")
                else:
                    lines.append(f"{role}: <span style='color:{t['danger']}'>«{html.escape(login)}» не найден</span>")
        self._show_lookup("<br>".join(lines))

    def _lookup_failed(self, error: str) -> None:
        self._lookup_finished()
        self._show_lookup(f"<span style='color:{self._tokens['danger']}'>Ошибка: {html.escape(error)}</span>")

    def _lookup_finished(self) -> None:
        self.lookup_btn.setText("Проверить ники на Twitch")
        self.lookup_btn.setEnabled(self.runner.state == "stopped")

    def _show_lookup(self, text: str) -> None:
        self.lookup_result.setText(text)
        self.lookup_result.show()

    # ---------- запуск / остановка ----------

    def _on_start(self) -> None:
        if self.runner.state != "stopped":
            return
        values = self._form_values()
        settings = bot_core.Settings.from_values(values)
        missing = settings.missing()
        self._highlight_missing(missing)
        if missing:
            QMessageBox.warning(self, "Не хватает настроек", "Заполните:\n• " + "\n• ".join(missing))
            return
        if not self._save_env(values):
            return
        self._stop_requested = False
        if self.runner.start(settings):
            self.tabs.setCurrentWidget(self.log_panel)
            self._poll_status()

    def _on_stop(self) -> None:
        if self.runner.state == "running":
            self._stop_requested = True
            self.runner.stop()
            self._poll_status()

    def _on_force_stop(self) -> None:
        if not self.runner.is_running:
            return
        answer = QMessageBox.warning(
            self, "Принудительная остановка",
            "Процесс бота будет завершён сразу. Открытые файлы записей могут не закрыться штатно "
            "и их хэши не попадут в лог. Продолжить?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._stop_requested = True
            self.runner.force_stop()

    def _open_auth(self, scopes: str) -> None:
        if self.runner.state != "running":
            return
        base = bot_core.Settings.from_values(self._form_values()).auth_base
        QDesktopServices.openUrl(QUrl(f"{base}?scopes={quote(scopes, safe=':')}&force_verify=true"))

    # ---------- периодические обновления ----------

    def _drain_logs(self) -> None:
        for _ in range(300):  # не больше N строк за один тик, чтобы окно не подвисало
            try:
                level, text = bot_core.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_panel.append(level, text)
            self._track_recording(text)

    def _track_recording(self, text: str) -> None:
        m = REC_START_RE.search(text)
        if m:
            self.rec_panel.mark_active(Path(m.group(1)))
            return
        m = REC_DONE_RE.search(text)
        if m:
            self.rec_panel.mark_finished(Path(m.group(1)), m.group(2), m.group(3))

    def _poll_status(self) -> None:
        self.runner.reap()  # подчищает завершившийся процесс и пишет итог в лог
        state = self.runner.state
        if state != self._last_state:
            prev, self._last_state = self._last_state, state
            self._apply_state(prev, state)

        count = self.runner.recording_count if state == "running" else 0
        if count != self._last_rec:
            prev_count, self._last_rec = self._last_rec, count
            self._apply_rec(prev_count, count)

        if state == "running" and self._started_at is not None:
            up = int(time.monotonic() - self._started_at)
            h, rem = divmod(up, 3600)
            self.uptime_label.setText(f"в работе {h:02d}:{rem // 60:02d}:{rem % 60:02d}")
        else:
            self.uptime_label.setText("")

    def _apply_state(self, prev: str | None, state: str) -> None:
        idle = state == "stopped"
        running = state == "running"
        for w in self._inputs:
            w.setEnabled(idle)
        self.act_save.setEnabled(idle)
        self.act_reload.setEnabled(idle)
        self.start_btn.setEnabled(idle)
        self.act_start.setEnabled(idle)
        self.stop_btn.setEnabled(running)
        self.act_stop.setEnabled(running)
        self.act_force.setEnabled(not idle)
        for w in (self.auth_bot_btn, self.auth_owner_btn, self.act_auth_bot, self.act_auth_owner):
            w.setEnabled(running)

        self.state_pill.setText(STATE_TEXT[state])
        self.state_pill.setProperty("state", state)
        repolish(self.state_pill)

        if running and prev != "running":
            self._started_at = time.monotonic()
        if idle:
            self._started_at = None
            if prev is not None:
                if not self._stop_requested and not self._closing:
                    self._notify("Бот остановился", "Процесс бота завершился сам - подробности в логе.",
                                 QSystemTrayIcon.MessageIcon.Warning)
                self._stop_requested = False
                self.rec_panel.clear_active()
                # Подтягиваем в поля ID, которые бот мог автоопределить и записать в .env
                if bot_core.ENV_PATH.exists():
                    self._load_form()
        if self.tray:
            self.tray.setToolTip(f"{APP_NAME} - {STATE_TEXT[state][2:].lower()}")
        self._update_title()

    def _apply_rec(self, prev: int, count: int) -> None:
        self.rec_pill.setVisible(count > 0)
        self.rec_pill.setText("● REC" if count == 1 else f"● REC × {count}")
        icon = self._icon_rec if count else self._icon_idle
        self.setWindowIcon(icon)
        self.header_logo.setPixmap(icon.pixmap(30, 30))
        if self.tray:
            self.tray.setIcon(icon)
        if count > prev:
            self._notify("Запись чата началась", "Сообщения чата сохраняются в файл.")
        elif count < prev and self.runner.state == "running":
            self._notify("Запись чата остановлена", "Файл закрыт, хэши записаны в лог.")
        self.rec_panel.refresh()
        self._update_title()

    def _update_title(self) -> None:
        title = APP_NAME
        if self._last_rec:
            title = "● REC - " + title
        if self._dirty:
            title += "  •  не сохранено"
        self.setWindowTitle(title)

    # ---------- трей и закрытие ----------

    def _notify(self, title: str, text: str, icon=QSystemTrayIcon.MessageIcon.Information) -> None:
        if self.tray and self.act_notify.isChecked():
            self.tray.showMessage(title, text, icon, 5000)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _save_prefs(self) -> None:
        self.qs.setValue("tray_minimize", self.act_tray.isChecked())
        self.qs.setValue("notify", self.act_notify.isChecked())

    def _focus_log_search(self) -> None:
        self.tabs.setCurrentWidget(self.log_panel)
        self.log_panel.focus_search()

    def _restore_window_state(self) -> None:
        geometry = self.qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        splitter = self.qs.value("splitter")
        if splitter is not None:
            self.splitter.restoreState(splitter)

    def _persist_window_state(self) -> None:
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("splitter", self.splitter.saveState())
        self._save_prefs()

    def quit_app(self) -> None:
        self._quit_requested = True
        self.close()

    def closeEvent(self, event) -> None:
        if self.tray and self.act_tray.isChecked() and not self._quit_requested:
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._notify(APP_NAME, "Окно свёрнуто в трей. Выйти можно из меню значка.")
            return

        if self.runner.is_running and not self._force_exit:
            event.ignore()
            if not self._closing:
                self._closing = True
                self._quit_requested = True
                self._stop_requested = True
                self.setWindowTitle("Останавливаю бота…")
                self.runner.stop()
                self._close_deadline = time.monotonic() + bot_core.STOP_GRACE_SEC + 5
                QTimer.singleShot(200, self._wait_and_close)
            return

        self._persist_window_state()
        self.rec_panel.close_windows()
        if self.tray:
            self.tray.hide()
        event.accept()
        QApplication.quit()

    def _wait_and_close(self) -> None:
        if not self.runner.is_running:
            self.runner.reap()
            self.close()
        elif time.monotonic() > self._close_deadline:
            # Не даём окну «зависнуть» навсегда: добиваем процесс и выходим.
            self.runner.force_stop()
            self.runner.join(2.0)
            self._force_exit = True
            self.close()
        else:
            QTimer.singleShot(200, self._wait_and_close)

    def _about(self) -> None:
        QMessageBox.about(
            self, "О программе",
            f"<b>{APP_NAME}</b><br><br>Записывает чат Twitch в текстовые файлы с хэшами SHA256/MD5.<br>"
            "Команды в чате: <code>!rec</code> - старт/стоп записи, <code>!up</code> - аптайм бота.<br><br>"
            f"Папка программы:<br>{html.escape(str(bot_core.BASE_DIR))}",
        )


# ==========================================
# ЗАПУСК
# ==========================================

def main() -> int:
    mp.freeze_support()  # обязательно для PyInstaller: иначе spawn-процесс откроет ещё одно окно
    if sys.platform == "win32":
        try:  # своя иконка в панели задач, а не значок python.exe
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{ORG_NAME}.gui")
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    system_dark = palette_is_dark(app.palette())  # запоминаем до того, как поставим свою палитру
    app.setStyle("Fusion")

    if bot_core is None:
        QMessageBox.critical(
            None, "Не удалось загрузить bot_core",
            f"{_CORE_IMPORT_ERROR}\n\nУстановите зависимости:\n"
            "pip install PySide6 twitchio asqlite aiohttp python-dotenv",
        )
        return 1

    window = MainWindow(system_dark_fallback=system_dark)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
