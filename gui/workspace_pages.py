"""Local analytics and archive tools for Twitch Chat Recorder.

All operations are offline and read-only except explicit exports and user-created
event notes. Active recordings are never modified or deleted by these pages.
"""
from __future__ import annotations

import csv
import hashlib
import heapq
import json
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QRectF, Signal, QObject, QRunnable, QThreadPool
from PySide6.QtGui import QColor, QPainter, QPen, QBrush, QPalette
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QProgressBar, QSlider, QPlainTextEdit, QFileDialog, QMessageBox,
    QFrame, QSpinBox, QAbstractItemView, QSizePolicy
)

from core.paths import STATE_DIR, DB_PATH

CHAT_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\] ([^:]+?): ?(.*)$")


@dataclass
class Message:
    stamp: datetime
    user: str
    text: str


def iter_messages(path: Path):
    """Stream parsed messages without loading an entire recording into memory."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = CHAT_RE.match(line.rstrip("\r\n"))
                if not match:
                    continue
                try:
                    stamp = datetime.strptime(match.group(1) + " " + match.group(2), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                yield Message(stamp, match.group(3).strip(), match.group(4))
    except OSError:
        return


def read_messages(path: Path, limit: int | None = None) -> list[Message]:
    messages = []
    for message in iter_messages(path):
        messages.append(message)
        if limit and len(messages) >= limit:
            break
    return messages


def archive_files(directory: Path) -> list[Path]:
    try:
        return sorted((p for p in directory.glob("*.txt") if p.is_file()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def human_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}" if unit != "Б" else f"{int(value)} Б"
        value /= 1024
    return f"{value:.1f} ТБ"


def card(title: str, value: str = "—", hint: str = "") -> tuple[QFrame, QLabel, QLabel]:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 12, 15, 12)
    layout.setSpacing(5)
    caption = QLabel(title.upper())
    caption.setStyleSheet("font-size: 8pt; font-weight: 700; letter-spacing: 1px; color: palette(mid);")
    number = QLabel(value)
    number.setStyleSheet("font-size: 20pt; font-weight: 750;")
    detail = QLabel(hint)
    detail.setWordWrap(True)
    detail.setStyleSheet("color: palette(mid);")
    layout.addWidget(caption)
    layout.addWidget(number)
    layout.addWidget(detail)
    return frame, number, detail


class Page(QWidget):
    def __init__(self, title: str, description: str, parent=None):
        super().__init__(parent)
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(22, 20, 22, 18)
        self.root.setSpacing(14)
        header = QVBoxLayout()
        eyebrow = QLabel("TWITCH CHAT RECORDER  /  WORKSPACE")
        eyebrow.setStyleSheet("color: palette(highlight); font-size: 8pt; font-weight: 750; letter-spacing: 2px;")
        heading = QLabel(title)
        heading.setObjectName("DashboardTitle")
        sub = QLabel(description)
        sub.setWordWrap(True)
        sub.setStyleSheet("color: palette(mid);")
        header.addWidget(eyebrow)
        header.addWidget(heading)
        header.addWidget(sub)
        self.root.addLayout(header)

    def refresh(self):
        pass


class TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class TaskRunner(QRunnable):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.signals = TaskSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.callback())
        except Exception as exc:
            self.signals.failed.emit(str(exc))


def scan_participants(directory: Path) -> dict[str, dict]:
    """Aggregate participant activity across every readable chat archive."""
    profiles: dict[str, dict] = {}
    for path in archive_files(directory):
        for message in iter_messages(path):
            key = message.user.casefold()
            profile = profiles.get(key)
            if profile is None:
                profile = {"user": message.user, "messages": 0, "streams": set(),
                           "first": message.stamp, "last": message.stamp}
                profiles[key] = profile
            profile["messages"] += 1
            profile["streams"].add(path.name)
            if message.stamp < profile["first"]:
                profile["first"] = message.stamp
            if message.stamp > profile["last"]:
                profile["last"] = message.stamp
    return profiles


class ParticipantsPage(Page):
    """Offline participant profiles aggregated across the local archive."""
    def __init__(self, owner):
        super().__init__("Участники архива", "История активности каждого автора во всех сохранённых стримах.")
        self.owner = owner
        self.profiles: dict[str, dict] = {}
        self._selected_user = None
        bar = QHBoxLayout()
        self.filter = QLineEdit(placeholderText="Найти участника…")
        self.filter.setClearButtonEnabled(True)
        self.refresh_btn = QPushButton("Пересканировать архив")
        self.refresh_btn.setProperty("kind", "primary")
        bar.addWidget(self.filter, 1)
        bar.addWidget(self.refresh_btn)
        self.root.addLayout(bar)
        self.status = QLabel("Статистика строится локально по сохранённым чатам.")
        self.status.setStyleSheet("color: palette(mid);")
        self.root.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Участник", "Сообщения", "Стримы", "Первое появление", "Последнее появление"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.root.addWidget(self.table, 3)
        self.detail_title = QLabel("Сообщения участника")
        self.root.addWidget(self.detail_title)
        self.messages = QTableWidget(0, 3)
        self.messages.setHorizontalHeaderLabels(["Время", "Сообщение", "Запись"])
        self.messages.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.messages.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.messages.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.messages.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.messages.cellDoubleClicked.connect(self.open_message)
        self.root.addWidget(self.messages, 2)
        self.filter.textChanged.connect(self.render_profiles)
        self.refresh_btn.clicked.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.select_profile)
        self.refresh()

    def refresh(self):
        self._selected_user = None
        self.messages.setRowCount(0)
        self.refresh_btn.setEnabled(False)
        self.status.setText("Сканирование архива…")
        directory = self.owner._recordings_dir()
        self._scan_task = TaskRunner(lambda: scan_participants(directory))
        self._scan_task.signals.finished.connect(self._scan_done)
        self._scan_task.signals.failed.connect(self._scan_failed)
        QThreadPool.globalInstance().start(self._scan_task)

    def _scan_done(self, profiles):
        self.profiles = profiles
        self._scan_task = None
        self.refresh_btn.setEnabled(True)
        total_messages = sum(item["messages"] for item in profiles.values())
        self.status.setText(
            f"Участников: {len(profiles):,} · сообщений: {total_messages:,} · данные не покидают компьютер."
            .replace(",", " ")
        )
        self.render_profiles()

    def _scan_failed(self, error):
        self._scan_task = None
        self.refresh_btn.setEnabled(True)
        self.status.setText(f"Не удалось просканировать архив: {error}")

    def render_profiles(self, *_):
        needle = self.filter.text().strip().casefold()
        rows = [item for item in self.profiles.values() if needle in item["user"].casefold()]
        rows.sort(key=lambda item: (-item["messages"], item["user"].casefold()))
        self.table.setRowCount(0)
        for profile in rows[:5000]:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = (profile["user"], str(profile["messages"]), str(len(profile["streams"])),
                      profile["first"].strftime("%Y-%m-%d %H:%M:%S"),
                      profile["last"].strftime("%Y-%m-%d %H:%M:%S"))
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        if len(rows) > 5000:
            self.status.setText(self.status.text() + " · показаны первые 5000 совпадений")

    def select_profile(self):
        selected = self.table.selectedItems()
        if not selected:
            return
        user = selected[0].text()
        if user == self._selected_user:
            return
        self._selected_user = user
        self.detail_title.setText(f"Последние сообщения: {user}")
        self.messages.setRowCount(0)
        self.status.setText(f"Загружаю сообщения участника {user}…")
        directory = self.owner._recordings_dir()

        def load_recent():
            paths = archive_files(directory)
            matches = (
                (message.stamp, message.text, path.name, str(path))
                for path in paths
                for message in iter_messages(path)
                if message.user.casefold() == user.casefold()
            )
            return user, heapq.nlargest(500, matches, key=lambda item: item[0])

        self._messages_task = TaskRunner(load_recent)
        self._messages_task.signals.finished.connect(self._messages_done)
        self._messages_task.signals.failed.connect(self._messages_failed)
        QThreadPool.globalInstance().start(self._messages_task)

    def _messages_done(self, result):
        user, rows = result
        self._messages_task = None
        if user != self._selected_user:
            return
        self.messages.setRowCount(0)
        for stamp, message, filename, path in sorted(rows, key=lambda item: item[0]):
            row = self.messages.rowCount()
            self.messages.insertRow(row)
            for column, value in enumerate((stamp.strftime("%Y-%m-%d %H:%M:%S"), message, filename)):
                item = QTableWidgetItem(value)
                if column == 2:
                    item.setData(Qt.ItemDataRole.UserRole, path)
                self.messages.setItem(row, column, item)
        self.status.setText(f"Показаны последние {len(rows)} сообщений участника {user}.")

    def _messages_failed(self, error):
        self._messages_task = None
        self.status.setText(f"Не удалось загрузить сообщения: {error}")

    def open_message(self, row, _column):
        item = self.messages.item(row, 2)
        if item:
            self.owner.open_workspace_recording(Path(item.data(Qt.ItemDataRole.UserRole)))


class SearchPage(Page):
    def __init__(self, owner):
        super().__init__("Поиск по архиву", "Найди сообщение, автора или фразу сразу во всех сохранённых чатах.")
        self.owner = owner
        bar = QHBoxLayout()
        self.query = QLineEdit(placeholderText="Например: gg, спасибо, username…")
        self.query.setClearButtonEnabled(True)
        self.scope = QComboBox()
        self.scope.addItems(["Сообщения и авторы", "Только сообщения", "Только авторы"])
        self.limit = QSpinBox()
        self.limit.setRange(100, 10000)
        self.limit.setValue(2000)
        self.limit.setSuffix(" результатов")
        self.search_btn = QPushButton("Найти")
        self.search_btn.setProperty("kind", "primary")
        bar.addWidget(self.query, 1)
        bar.addWidget(self.scope)
        bar.addWidget(self.limit)
        bar.addWidget(self.search_btn)
        self.root.addLayout(bar)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Время", "Автор", "Сообщение", "Запись"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.open_result)
        self.root.addWidget(self.table, 1)
        self.status = QLabel("Поиск выполняется локально по файлам записей. Ничего не отправляется в сеть.")
        self.status.setStyleSheet("color: palette(mid);")
        self.root.addWidget(self.status)
        self.search_btn.clicked.connect(self.search)
        self.query.returnPressed.connect(self.search)

    def search(self):
        needle = self.query.text().strip().casefold()
        if not needle:
            self.status.setText("Введи текст для поиска.")
            return
        self.search_btn.setEnabled(False)
        self.status.setText("Идёт поиск по архиву…")
        self.table.setRowCount(0)
        scope = self.scope.currentIndex()
        limit = self.limit.value()
        directory = self.owner._recordings_dir()

        def scan():
            found = []
            scanned = 0
            for path in archive_files(directory):
                scanned += 1
                for message in iter_messages(path):
                    user_hit = needle in message.user.casefold()
                    text_hit = needle in message.text.casefold()
                    if (scope == 0 and (user_hit or text_hit)) or (scope == 1 and text_hit) or (scope == 2 and user_hit):
                        found.append((message, path))
                        if len(found) >= limit:
                            break
                if len(found) >= limit:
                    break
            return found, scanned

        self._task = TaskRunner(scan)
        self._task.signals.finished.connect(self._search_done)
        self._task.signals.failed.connect(self._search_failed)
        QThreadPool.globalInstance().start(self._task)

    def _search_done(self, result):
        found, scanned = result
        for message, path in found:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [message.stamp.strftime("%Y-%m-%d %H:%M:%S"), message.user, message.text, path.name]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 3:
                    item.setData(Qt.ItemDataRole.UserRole, str(path))
                self.table.setItem(row, col, item)
        self.status.setText(f"Найдено: {len(found):,} · просмотрено файлов: {scanned:,}".replace(",", " "))
        self.search_btn.setEnabled(True)
        self._task = None

    def _search_failed(self, error):
        self.status.setText(f"Ошибка поиска: {error}")
        self.search_btn.setEnabled(True)
        self._task = None

    def open_result(self, row, _column):
        item = self.table.item(row, 3)
        if item:
            self.owner.open_workspace_recording(Path(item.data(Qt.ItemDataRole.UserRole)))


class BarChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.values: list[tuple[str, int]] = []
        self.setMinimumHeight(170)

    def set_values(self, values):
        self.values = list(values)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(12, 12, -12, -28)
        if not self.values:
            painter.setPen(self.palette().color(QPalette.ColorRole.Mid))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Пока нет данных для графика")
            return
        maximum = max(1, max(v for _, v in self.values))
        gap = 5
        width = max(3, (rect.width() - gap * (len(self.values) - 1)) / len(self.values))
        for index, (label, value) in enumerate(self.values):
            height = max(2, (rect.height() - 24) * value / maximum)
            x = rect.left() + index * (width + gap)
            y = rect.bottom() - height
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().color(QPalette.ColorRole.Highlight))
            painter.drawRoundedRect(QRectF(x, y, width, height), 4, 4)
            painter.setPen(self.palette().color(self.palette().ColorRole.Mid))
            painter.drawText(QRectF(x - 4, rect.bottom() + 4, width + 8, 18),
                             Qt.AlignmentFlag.AlignHCenter, label)
        painter.end()


class ReportsPage(Page):
    def __init__(self, owner):
        super().__init__("Отчёты", "Сводка по отдельному стриму: объём чата, активные участники и ритм общения.")
        self.owner = owner
        row = QHBoxLayout()
        self.file = QComboBox()
        self.refresh_btn = QPushButton("Обновить")
        self.refresh_btn.setProperty("kind", "primary")
        row.addWidget(QLabel("Запись"))
        row.addWidget(self.file, 1)
        row.addWidget(self.refresh_btn)
        self.root.addLayout(row)
        metrics = QGridLayout()
        self.metric_widgets = []
        for i, title in enumerate(("Сообщения", "Участники", "Период", "Средний темп")):
            frame, value, hint = card(title)
            metrics.addWidget(frame, 0, i)
            self.metric_widgets.append((value, hint))
        self.root.addLayout(metrics)
        self.chart = BarChart()
        chart_frame = QFrame()
        chart_frame.setObjectName("Card")
        chart_layout = QVBoxLayout(chart_frame)
        chart_layout.addWidget(QLabel("АКТИВНОСТЬ ПО ЧАСАМ"))
        chart_layout.addWidget(self.chart)
        self.root.addWidget(chart_frame, 1)
        self.top = QTableWidget(0, 2)
        self.top.setHorizontalHeaderLabels(["Участник", "Сообщения"])
        self.top.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.top.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.root.addWidget(self.top, 1)
        self.refresh_btn.clicked.connect(self.refresh)
        self.file.currentIndexChanged.connect(lambda *_: self.refresh())
        self.refresh()

    def refresh(self):
        current = self.file.currentData()
        self.file.blockSignals(True)
        self.file.clear()
        for path in archive_files(self.owner._recordings_dir()):
            self.file.addItem(path.name, str(path))
        index = self.file.findData(current) if current else 0
        self.file.setCurrentIndex(max(0, index))
        self.file.blockSignals(False)
        self.analyze()

    def analyze(self):
        path = Path(self.file.currentData()) if self.file.currentData() else None
        messages = read_messages(path) if path and path.is_file() else []
        users = Counter(m.user for m in messages)
        hours = Counter(m.stamp.strftime("%H") for m in messages)
        if messages:
            duration = max(1, int((messages[-1].stamp - messages[0].stamp).total_seconds()))
            minutes = duration / 60
            period = f"{minutes:.0f} мин"
            rate = f"{len(messages) / max(1, duration / 60):.1f} / мин"
            self.metric_widgets[0][0].setText(f"{len(messages):,}".replace(",", " "))
            self.metric_widgets[1][0].setText(str(len(users)))
            self.metric_widgets[2][0].setText(period)
            self.metric_widgets[3][0].setText(rate)
            self.metric_widgets[0][1].setText(path.name)
            self.metric_widgets[1][1].setText("Уникальных авторов")
            self.metric_widgets[2][1].setText(messages[0].stamp.strftime("%H:%M") + " — " + messages[-1].stamp.strftime("%H:%M"))
            self.metric_widgets[3][1].setText("Сообщений в минуту")
        else:
            for value, hint in self.metric_widgets:
                value.setText("—")
                hint.setText("Нет данных")
        self.chart.set_values([(f"{h}:00", hours.get(h, 0)) for h in [f"{i:02d}" for i in range(24)]])
        self.top.setRowCount(0)
        for user, count in users.most_common(12):
            row = self.top.rowCount()
            self.top.insertRow(row)
            self.top.setItem(row, 0, QTableWidgetItem(user))
            self.top.setItem(row, 1, QTableWidgetItem(str(count)))


class ReplayPage(Page):
    def __init__(self, owner):
        super().__init__("Воспроизведение", "Пересматривай ход чата с управлением скоростью и переходом по временной шкале.")
        self.owner = owner
        bar = QHBoxLayout()
        self.file = QComboBox()
        self.load_btn = QPushButton("Загрузить")
        self.play_btn = QPushButton("▶ Воспроизвести")
        self.play_btn.setProperty("kind", "primary")
        self.speed = QComboBox()
        for label, value in (("0.5×", 0.5), ("1×", 1), ("2×", 2), ("4×", 4)):
            self.speed.addItem(label, value)
        bar.addWidget(self.file, 1)
        bar.addWidget(self.load_btn)
        bar.addWidget(self.play_btn)
        bar.addWidget(self.speed)
        self.root.addLayout(bar)
        self.chat = QPlainTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setObjectName("ChatView")
        self.chat.setMaximumBlockCount(2500)
        self.root.addWidget(self.chat, 1)
        controls = QHBoxLayout()
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.clock = QLabel("00:00 / 00:00")
        controls.addWidget(self.position, 1)
        controls.addWidget(self.clock)
        self.root.addLayout(controls)
        self.messages: list[Message] = []
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.advance)
        self.load_btn.clicked.connect(self.load)
        self.play_btn.clicked.connect(self.toggle_play)
        self.position.sliderMoved.connect(self.seek)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        self.refresh()

    def refresh(self):
        current = self.file.currentData()
        self.file.clear()
        for path in archive_files(self.owner._recordings_dir()):
            self.file.addItem(path.name, str(path))
        if current:
            self.file.setCurrentIndex(max(0, self.file.findData(current)))

    def load(self):
        path = Path(self.file.currentData()) if self.file.currentData() else None
        self.messages = read_messages(path) if path and path.is_file() else []
        self.timer.stop()
        self.play_btn.setText("▶ Воспроизвести")
        self.chat.clear()
        self.position.setRange(0, max(0, len(self.messages) - 1))
        self.position.setValue(0)
        self.render_until(0)
        self.update_clock()

    def render_until(self, index):
        self.chat.clear()
        for message in self.messages[:max(0, index) + 1]:
            self.chat.appendPlainText(f"[{message.stamp:%H:%M:%S}] {message.user}: {message.text}")
        if self.messages:
            self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def toggle_play(self):
        if not self.messages:
            self.load()
        if not self.messages:
            return
        if self.timer.isActive():
            self.timer.stop()
            self.play_btn.setText("▶ Продолжить")
        else:
            if self.position.value() >= len(self.messages) - 1:
                self.position.setValue(0)
                self.render_until(0)
            self.timer.start()
            self.play_btn.setText("Ⅱ Пауза")

    def advance(self):
        step = max(1, int(self.speed.currentData() or 1))
        next_index = min(len(self.messages) - 1, self.position.value() + step)
        self.position.setValue(next_index)
        self.render_until(next_index)
        self.update_clock()
        if next_index >= len(self.messages) - 1:
            self.timer.stop()
            self.play_btn.setText("▶ Повторить")

    def seek(self, index):
        self.timer.stop()
        self.play_btn.setText("▶ Воспроизвести")
        self.render_until(index)
        self.update_clock()

    def _speed_changed(self, *_):
        self.timer.setInterval(max(80, int(500 / float(self.speed.currentData() or 1))))

    def update_clock(self):
        if not self.messages:
            self.clock.setText("00:00 / 00:00")
            return
        first = self.messages[0].stamp
        last = self.messages[-1].stamp
        current = self.messages[self.position.value()].stamp
        self.clock.setText(f"{current-first} / {last-first}")


class ComparePage(Page):
    def __init__(self, owner):
        super().__init__("Сравнение стримов", "Сопоставь две записи и увидь, чем отличалась активность чата.")
        self.owner = owner
        row = QHBoxLayout()
        self.first = QComboBox()
        self.second = QComboBox()
        self.compare_btn = QPushButton("Сравнить")
        self.compare_btn.setProperty("kind", "primary")
        row.addWidget(self.first, 1)
        row.addWidget(QLabel("против"))
        row.addWidget(self.second, 1)
        row.addWidget(self.compare_btn)
        self.root.addLayout(row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Показатель", "Первый стрим", "Второй стрим", "Разница"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.root.addWidget(self.table, 1)
        self.summary = QLabel("Выбери две записи для сравнения.")
        self.summary.setWordWrap(True)
        self.root.addWidget(self.summary)
        self.compare_btn.clicked.connect(self.compare)
        self.refresh()

    def refresh(self):
        old_a, old_b = self.first.currentData(), self.second.currentData()
        files = archive_files(self.owner._recordings_dir())
        for combo, old in ((self.first, old_a), (self.second, old_b)):
            combo.clear()
            for path in files:
                combo.addItem(path.name, str(path))
            if old:
                combo.setCurrentIndex(max(0, combo.findData(old)))
        if self.second.count() > 1 and self.second.currentIndex() == self.first.currentIndex():
            self.second.setCurrentIndex(1)

    def compare(self):
        a = Path(self.first.currentData()) if self.first.currentData() else None
        b = Path(self.second.currentData()) if self.second.currentData() else None
        if not a or not b or a == b:
            self.summary.setText("Нужно выбрать две разные записи.")
            return
        ma, mb = read_messages(a), read_messages(b)
        ua, ub = Counter(m.user for m in ma), Counter(m.user for m in mb)
        def duration(items):
            return max(0, int((items[-1].stamp-items[0].stamp).total_seconds())) if len(items) > 1 else 0
        rows = [
            ("Сообщения", len(ma), len(mb)),
            ("Участники", len(ua), len(ub)),
            ("Длительность, мин", round(duration(ma)/60), round(duration(mb)/60)),
            ("Сообщений в минуту", round(len(ma)/max(1, duration(ma)/60), 1), round(len(mb)/max(1, duration(mb)/60), 1)),
        ]
        self.table.setRowCount(len(rows))
        for index, (name, av, bv) in enumerate(rows):
            for col, value in enumerate((name, str(av), str(bv), f"{bv-av:+g}" if isinstance(av, (int,float)) and isinstance(bv,(int,float)) else "—")):
                self.table.setItem(index, col, QTableWidgetItem(str(value)))
        common = len(set(ua) & set(ub))
        self.summary.setText(f"Общих участников: {common}. Уникальных только в первом: {len(set(ua)-set(ub))}; только во втором: {len(set(ub)-set(ua))}.")


class ArchivePage(Page):
    def __init__(self, owner):
        super().__init__("Архив и здоровье данных", "Контроль размера, целостности и состояния локальных записей.")
        self.owner = owner
        row = QHBoxLayout()
        self.folder = QLabel("Папка записей")
        self.folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.check_btn = QPushButton("Проверить целостность")
        self.check_btn.setProperty("kind", "primary")
        self.open_btn = QPushButton("Открыть папку")
        row.addWidget(self.folder, 1)
        row.addWidget(self.open_btn)
        row.addWidget(self.check_btn)
        self.root.addLayout(row)
        grid = QGridLayout()
        self.metrics = []
        for i, title in enumerate(("Файлы", "Общий размер", "Сообщения", "Пустые файлы")):
            frame, value, hint = card(title)
            grid.addWidget(frame, 0, i)
            self.metrics.append((value, hint))
        self.root.addLayout(grid)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("Результаты проверки появятся здесь.")
        self.root.addWidget(self.result, 1)
        self.check_btn.clicked.connect(self.check)
        self.open_btn.clicked.connect(self.open_folder)
        self.refresh()

    def refresh(self):
        directory = self.owner._recordings_dir()
        self.folder.setText(str(directory))
        files = archive_files(directory)
        total = 0
        empty = 0
        messages = 0
        for path in files:
            try:
                size = path.stat().st_size
                total += size
                empty += size == 0

            except OSError:
                continue
        values = (str(len(files)), human_size(total), "—", str(empty))
        hints = ("Текстовых записей", "На диске", "Посчитается при проверке", "Требуют внимания" if empty else "Нет пустых файлов")
        for (value, hint), v, h in zip(self.metrics, values, hints):
            value.setText(v)
            hint.setText(h)

    def open_folder(self):
        directory = self.owner._recordings_dir()
        directory.mkdir(parents=True, exist_ok=True)
        from .helpers import open_path
        open_path(directory)

    def check(self):
        files = archive_files(self.owner._recordings_dir())
        self.check_btn.setEnabled(False)
        self.result.setPlainText(f"Проверка {len(files)} файлов в фоновом режиме…")

        def inspect():
            lines = []
            issues = 0
            messages_total = 0
            for path in files:
                try:
                    digest = hashlib.sha256()
                    with path.open("rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    parsed = sum(1 for _ in iter_messages(path))
                    messages_total += parsed
                    size = path.stat().st_size
                    if not size or not parsed:
                        issues += 1
                        lines.append(f"⚠ {path.name}: размер {size} Б, распознано сообщений: {parsed}")
                    else:
                        lines.append(f"✓ {path.name}: SHA256 {digest.hexdigest()[:16]}… · {parsed} сообщений")
                except OSError as exc:
                    issues += 1
                    lines.append(f"✕ {path.name}: {exc}")
            return lines, issues, messages_total

        self._check_task = TaskRunner(inspect)
        self._check_task.signals.finished.connect(self._check_done)
        self._check_task.signals.failed.connect(self._check_failed)
        QThreadPool.globalInstance().start(self._check_task)

    def _check_done(self, result):
        lines, issues, messages_total = result
        self.result.setPlainText("\n".join(lines) + f"\n\nГотово. Сообщений: {messages_total:,}. Проблемных файлов: {issues}. Файлы не изменялись.".replace(",", " "))
        self.metrics[2][0].setText(f"{messages_total:,}".replace(",", " "))
        self.metrics[2][1].setText("Распознанных сообщений")
        self.check_btn.setEnabled(True)
        self._check_task = None

    def _check_failed(self, error):
        self.result.setPlainText(f"Проверка не завершена: {error}")
        self.check_btn.setEnabled(True)
        self._check_task = None


class EventsPage(Page):
    def __init__(self, owner):
        super().__init__("События и заметки", "Создавай собственные отметки и заметки к записям, не меняя исходные чаты.")
        self.owner = owner
        self.storage = STATE_DIR / "workspace_events.json"
        self.events = self._load_events()
        row = QHBoxLayout()
        self.file = QComboBox()
        self.record_time = QLineEdit(placeholderText="Время в записи: ЧЧ:ММ:СС")
        self.record_time.setMaximumWidth(190)
        self.note = QLineEdit(placeholderText="Например: важный момент, розыгрыш, рейд…")
        self.add_btn = QPushButton("＋ Добавить")
        self.add_btn.setProperty("kind", "primary")
        row.addWidget(self.file, 1)
        row.addWidget(self.record_time)
        row.addWidget(self.note, 2)
        row.addWidget(self.add_btn)
        self.root.addLayout(row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Создано", "Время в записи", "Запись", "Событие / заметка"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self.open_event)
        self.root.addWidget(self.table, 1)
        self.add_btn.clicked.connect(self.add_event)
        self.refresh()

    def _load_events(self):
        try:
            data = json.loads(self.storage.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_events(self):
        self.storage.parent.mkdir(parents=True, exist_ok=True)
        temp = self.storage.with_suffix(".tmp")
        temp.write_text(json.dumps(self.events, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.storage)

    def refresh(self):
        current = self.file.currentData()
        self.file.clear()
        for path in archive_files(self.owner._recordings_dir()):
            self.file.addItem(path.name, str(path))
        if current:
            self.file.setCurrentIndex(max(0, self.file.findData(current)))
        self.table.setRowCount(0)
        for event in sorted(self.events, key=lambda x: x.get("created", ""), reverse=True):
            row = self.table.rowCount()
            self.table.insertRow(row)
            for col, value in enumerate((event.get("created", ""), event.get("recording_time", "—"),
                                        Path(event.get("file", "")).name, event.get("note", ""))):
                cell = QTableWidgetItem(value)
                if col == 2:
                    cell.setData(Qt.ItemDataRole.UserRole, event.get("file", ""))
                self.table.setItem(row, col, cell)

    def add_event(self):
        path = self.file.currentData()
        note = self.note.text().strip()
        recording_time = self.record_time.text().strip()
        if not path or not note:
            QMessageBox.information(self, "Заметка", "Выбери запись и введи текст заметки.")
            return
        if recording_time and not re.fullmatch(r"\d{2}:\d{2}:\d{2}", recording_time):
            QMessageBox.information(self, "Время", "Время должно быть в формате ЧЧ:ММ:СС.")
            return
        self.events.append({"created": datetime.now().astimezone().isoformat(timespec="seconds"),
                            "file": path, "recording_time": recording_time or "—",
                            "note": note, "kind": "manual"})
        try:
            self._save_events()
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить заметку:\n{exc}")
            return
        self.note.clear()
        self.refresh()

    def open_event(self, row, _column):
        item = self.table.item(row, 2)
        if item:
            self.owner.open_workspace_recording(Path(item.data(Qt.ItemDataRole.UserRole) or
                                                       self.file.currentData() or ""))
    

class MonitorPage(Page):
    def __init__(self, owner):
        super().__init__("Мониторинг", "Состояние бота, активных записей и недавних событий приложения.")
        self.owner = owner
        grid = QGridLayout()
        self.metrics = []
        for i, title in enumerate(("Бот", "Активные записи", "Файлов в архиве", "SQLite", "Обновлено")):
            frame, value, hint = card(title)
            grid.addWidget(frame, 0, i)
            self.metrics.append((value, hint))
        self.root.addLayout(grid)
        self.active = QPlainTextEdit()
        self.active.setReadOnly(True)
        self.active.setMaximumHeight(130)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.root.addWidget(QLabel("АКТИВНОСТЬ"))
        self.root.addWidget(self.active)
        self.root.addWidget(QLabel("ПОСЛЕДНИЕ СОБЫТИЯ"))
        self.root.addWidget(self.log, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def refresh(self):
        owner = self.owner
        state = getattr(owner.runner, "state", "unknown")
        active = sorted(getattr(owner.rec_panel, "_active", set()))
        files = archive_files(owner._recordings_dir())
        db_state = "Нет базы"
        db_hint = "tokens.db"
        if DB_PATH.exists():
            try:
                with sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=0.3) as connection:
                    db_state = str(connection.execute("PRAGMA quick_check").fetchone()[0])
                db_hint = "Проверка SQLite"
            except (sqlite3.Error, OSError):
                db_state = "Ошибка"
                db_hint = "База недоступна"
        vals = ({"running":"Работает", "stopping":"Останавливается", "stopped":"Остановлен"}.get(state, str(state)),
                str(len(active)), str(len(files)), db_state, time.strftime("%H:%M:%S"))
        hints = ("Состояние BotService", "Сейчас записываются", "Локальный архив", db_hint, "Локальное время")
        for (value, hint), v, h in zip(self.metrics, vals, hints):
            value.setText(v)
            hint.setText(h)
        self.active.setPlainText("\n".join(active) if active else "Нет активных записей.")
        entries = list(getattr(owner.log_panel, "_entries", []))[-40:]
        self.log.setPlainText("\n".join(str(item[-1]) for item in entries) if entries else "Пока нет событий.")


class ExportPage(Page):
    def __init__(self, owner):
        super().__init__("Экспорт", "Сохраняй архивы в удобном формате для анализа и резервного копирования.")
        self.owner = owner
        row = QHBoxLayout()
        self.file = QComboBox()
        self.format = QComboBox()
        self.format.addItems(["TXT", "CSV", "JSON"])
        self.from_time = QLineEdit(placeholderText="От ЧЧ:ММ:СС")
        self.from_time.setMaximumWidth(130)
        self.to_time = QLineEdit(placeholderText="До ЧЧ:ММ:СС")
        self.to_time.setMaximumWidth(130)
        self.export_btn = QPushButton("Экспортировать…")
        self.export_btn.setProperty("kind", "primary")
        row.addWidget(self.file, 1)
        row.addWidget(self.from_time)
        row.addWidget(self.to_time)
        row.addWidget(self.format)
        row.addWidget(self.export_btn)
        self.root.addLayout(row)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Предпросмотр выбранной записи.")
        self.root.addWidget(self.preview, 1)
        self.status = QLabel("Экспорт создаёт отдельный файл и не меняет оригинал.")
        self.status.setStyleSheet("color: palette(mid);")
        self.root.addWidget(self.status)
        self.file.currentIndexChanged.connect(self.preview_file)
        self.format.currentIndexChanged.connect(self.preview_file)
        self.export_btn.clicked.connect(self.export)
        self.refresh()

    def refresh(self):
        current = self.file.currentData()
        self.file.clear()
        for path in archive_files(self.owner._recordings_dir()):
            self.file.addItem(path.name, str(path))
        if current:
            self.file.setCurrentIndex(max(0, self.file.findData(current)))
        self.preview_file()

    def preview_file(self, *_):
        path = Path(self.file.currentData()) if self.file.currentData() else None
        if not path or not path.is_file():
            self.preview.setPlainText("Архив пока пуст.")
            return
        messages = read_messages(path, 8)
        self.preview.setPlainText("\n".join(f"[{m.stamp:%Y-%m-%d %H:%M:%S}] {m.user}: {m.text}" for m in messages)
                                  or "Не удалось распознать сообщения в этом файле.")

    def export(self):
        path = Path(self.file.currentData()) if self.file.currentData() else None
        if not path or not path.is_file():
            return
        kind = self.format.currentText().lower()
        suffix = {"txt": ".txt", "csv": ".csv", "json": ".json"}[kind]
        target, _ = QFileDialog.getSaveFileName(self, "Экспорт записи", str(path.with_suffix(suffix)),
                                                 f"{kind.upper()} (*{suffix})")
        if not target:
            return
        start_time = self.from_time.text().strip()
        end_time = self.to_time.text().strip()
        for value in (start_time, end_time):
            if value and not re.fullmatch(r"\d{2}:\d{2}:\d{2}", value):
                QMessageBox.information(self, "Временной диапазон", "Используй формат ЧЧ:ММ:СС.")
                return
        def selected_messages():
            for message in iter_messages(path):
                clock = message.stamp.strftime("%H:%M:%S")
                if start_time and end_time and start_time > end_time:
                    matches = clock >= start_time or clock <= end_time
                else:
                    matches = (not start_time or clock >= start_time) and (not end_time or clock <= end_time)
                if matches:
                    yield message
        count = 0
        try:
            if kind == "txt":
                with open(target, "w", encoding="utf-8") as stream:
                    for message in selected_messages():
                        stream.write(f"[{message.stamp:%Y-%m-%d %H:%M:%S}] {message.user}: {message.text}\n")
                        count += 1
            elif kind == "csv":
                with open(target, "w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["timestamp", "user", "message"])
                    for message in selected_messages():
                        writer.writerow((message.stamp.isoformat(sep=" "), message.user, message.text))
                        count += 1
            else:
                with open(target, "w", encoding="utf-8") as stream:
                    stream.write("[\n")
                    first = True
                    for message in selected_messages():
                        if not first:
                            stream.write(",\n")
                        json.dump({"timestamp": message.stamp.isoformat(sep=" "),
                                   "user": message.user, "message": message.text},
                                  stream, ensure_ascii=False)
                        first = False
                        count += 1
                    stream.write("\n]\n")
        except OSError as exc:
            QMessageBox.critical(self, "Экспорт", f"Не удалось сохранить файл:\n{exc}")
            return
        self.status.setText(f"Экспортировано {count:,} сообщений → {target}".replace(",", " "))


class WorkspacePages:
    """Owns the standalone archive and analysis pages."""
    def __init__(self, owner):
        self.pages = {
            "participants": ParticipantsPage(owner),
            "search": SearchPage(owner),
            "reports": ReportsPage(owner),
            "replay": ReplayPage(owner),
            "compare": ComparePage(owner),
            "archive": ArchivePage(owner),
            "events": EventsPage(owner),
            "monitor": MonitorPage(owner),
            "export": ExportPage(owner),
        }

    def refresh(self, key: str):
        page = self.pages.get(key)
        if page is not None:
            page.refresh()
