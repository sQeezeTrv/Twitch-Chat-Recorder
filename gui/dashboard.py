"""Главная панель: компактный обзор реального состояния Twitch Chat Recorder."""
from ._common import *
from .helpers import make_card, muted_label
from PySide6.QtWidgets import QGridLayout


class Dashboard(QWidget):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self._tokens = None
        page = QVBoxLayout(self)
        page.setContentsMargins(18, 16, 18, 16)
        page.setSpacing(14)

        heading = QLabel("Главная")
        heading.setObjectName("DashboardTitle")
        page.addWidget(heading)
        page.addWidget(muted_label("Состояние бота, эфира и локальных записей"))

        grid = QGridLayout()
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.cards = {}
        definitions = [
            ("bot", "Состояние бота", "Остановлен"),
            ("uptime", "Время работы", "—"),
            ("viewers", "Зрители на стриме", "Проверяем…"),
            ("recordings", "Записи чата", "0 активных"),
            ("files", "Файлы записей", "0"),
            ("account", "Канал", "Не указан"),
        ]
        for index, (key, title, value) in enumerate(definitions):
            card, layout = make_card(title)
            value_label = QLabel(value)
            value_label.setObjectName("DashboardValue")
            value_label.setWordWrap(True)
            layout.addWidget(value_label)
            self.cards[key] = value_label
            grid.addWidget(card, index // 3, index % 3)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        page.addLayout(grid)

        lower = QHBoxLayout()
        lower.setSpacing(12)
        quick_card, quick_layout = make_card("Быстрые действия")
        actions = QHBoxLayout()
        self.start_button = QPushButton("▶  Запустить бота")
        self.start_button.setProperty("kind", "primary")
        self.start_button.clicked.connect(lambda: self.window._on_start())
        self.stop_button = QPushButton("■  Остановить")
        self.stop_button.setProperty("kind", "danger")
        self.stop_button.clicked.connect(self.window._on_stop)
        self.open_logs_button = QPushButton("Открыть лог")
        self.open_logs_button.clicked.connect(self.window.show_log)
        self.open_records_button = QPushButton("Открыть записи")
        self.open_records_button.clicked.connect(self.window.show_recordings)
        for button in (self.start_button, self.stop_button, self.open_logs_button, self.open_records_button):
            actions.addWidget(button)
        self.auth_status = muted_label("Авторизация: проверяем…")
        self.auth_status.setObjectName("DashboardAuth")
        quick_layout.addWidget(self.auth_status)
        quick_layout.addLayout(actions)
        lower.addWidget(quick_card, 3)

        recent_card, recent_layout = make_card("Последние события")
        self.recent = QLabel("Пока нет сообщений")
        self.recent.setObjectName("DashboardRecent")
        self.recent.setWordWrap(True)
        recent_layout.addWidget(self.recent)
        lower.addWidget(recent_card, 2)
        page.addLayout(lower)
        page.addStretch(1)

    def set_tokens(self, tokens: dict) -> None:
        self._tokens = tokens

    @staticmethod
    def _compact_event(message: str) -> str:
        """Keep only the event headline; detailed diagnostics stay in the log."""
        message = str(message).strip()
        message = TIME_PREFIX_RE.sub("", message, count=1)
        message = message.splitlines()[0].strip() if message else ""
        known = (
            (r"^Файл \.env не найден", "Файл .env не найден"),
            (r"^Подключение к Twitch успешно установлено", "Подключение к Twitch установлено"),
            (r"^Настройки сохранены", "Настройки сохранены"),
            (r"^Запись начата:", "Запись чата запущена"),
            (r"^Запись остановлена", "Запись чата остановлена"),
        )
        for pattern, headline in known:
            if re.search(pattern, message, re.IGNORECASE):
                return headline
        message = re.split(r"(?<=[.!?])\\s+", message, maxsplit=1)[0].strip()
        return message.rstrip(" .")[:84].rstrip()

    def update_data(self, *, state: str, uptime: str, recording_count: int,
                    files_count: int, setup_ready: bool, account: str,
                    auth_text: str, viewer_text: str, recent: list) -> None:
        labels = {"running": "● Запущен", "stopping": "● Останавливается…",
                  "stopped": "● Остановлен"}
        self.cards["bot"].setText(labels.get(state, state))
        self.cards["uptime"].setText(uptime)
        self.cards["viewers"].setText(viewer_text)
        self.cards["recordings"].setText(f"{recording_count} активных")
        self.cards["files"].setText(str(files_count))
        self.cards["account"].setText(account)
        self.auth_status.setText("Авторизация: " + auth_text)
        self.start_button.setEnabled(state == "stopped" and setup_ready)
        self.stop_button.setEnabled(state == "running")
        recent_lines = []
        for _level, message in reversed(recent):
            headline = self._compact_event(message)
            if headline:
                recent_lines.append(headline)
        self.recent.setText("\n".join(recent_lines) if recent_lines else "Пока нет сообщений")
