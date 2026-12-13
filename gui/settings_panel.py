"""Settings panel construction for the main window.

The window remains the controller for now; this builder keeps the existing
callbacks and widget attributes intact while isolating the layout code.
"""
from ._common import *
from .helpers import make_card, make_form, muted_label


def build_settings_panel(window) -> QWidget:
    """Build the settings form and attach its widgets to the owning window."""
    self = window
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
    self.edits["TWITCH_CLIENT_ID"].textChanged.connect(lambda *_: self.lookup_result.hide())
    self.edits["TWITCH_CLIENT_SECRET"].textChanged.connect(lambda *_: self.lookup_result.hide())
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
    self.auth_bot_btn.clicked.connect(lambda: self._open_auth(core.BOT_SCOPES))
    self.auth_owner_btn.clicked.connect(lambda: self._open_auth(core.OWNER_SCOPES))
    row.addWidget(self.auth_bot_btn)
    row.addWidget(self.auth_owner_btn)
    auth_lay.addLayout(row)

    from .animations import AnimatedStack

    window.settings_cards = {
        "app": app_card,
        "accounts": acc_card,
        "recording": rec_card,
        "auth": auth_card,
    }
    window.settings_pages = {}
    settings_stack = AnimatedStack()
    window.settings_stack = settings_stack

    # Записи чата входят в то же меню, но сохраняют собственный интерфейс.
    records_content = QWidget()
    records_layout = QVBoxLayout(records_content)
    records_layout.setContentsMargins(8, 8, 8, 8)
    records_layout.setSpacing(10)
    records_title = QLabel("Записи чата")
    records_title.setObjectName("SettingsPageTitle")
    records_layout.addWidget(records_title)
    records_layout.addWidget(muted_label("Просмотр, поиск и управление локальными записями."))
    records_layout.addWidget(window.rec_panel, 1)
    settings_stack.addWidget(records_content)
    window.settings_pages["recordings"] = records_content

    page_titles = {
        "app": "Приложение Twitch", "accounts": "Аккаунты",
        "recording": "Запись чата", "auth": "Авторизация",
    }
    descriptions = {
        "app": "Данные приложения из Twitch Developer Console.",
        "accounts": "Укажи аккаунт бота и канал, сообщения которого нужно записывать.",
        "recording": "Папка, параметры опроса эфира и автоматическая запись.",
        "auth": "Подключение бота и владельца канала через Twitch OAuth.",
    }
    for key, card in window.settings_cards.items():
        page_content = QWidget()
        page_layout = QVBoxLayout(page_content)
        page_layout.setContentsMargins(8, 8, 8, 8)
        page_layout.setSpacing(10)
        page_title = QLabel(page_titles[key])
        page_title.setObjectName("SettingsPageTitle")
        page_description = muted_label(descriptions[key])
        page_layout.addWidget(page_title)
        page_layout.addWidget(page_description)
        card.setMaximumWidth(900)
        page_layout.addWidget(card, 0, Qt.AlignmentFlag.AlignLeft)
        page_layout.addStretch(1)

        page = QScrollArea()
        page.setObjectName("SettingsPage")
        page.setWidgetResizable(True)
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setWidget(page_content)
        settings_stack.addWidget(page)
        window.settings_pages[key] = page

    # Внутренняя навигация объединяет записи и все настройки в одном разделе.
    menu = QFrame()
    menu.setObjectName("SettingsNav")
    menu.setFixedWidth(164)
    menu_layout = QVBoxLayout(menu)
    menu_layout.setContentsMargins(0, 0, 8, 0)
    menu_layout.setSpacing(5)
    window.settings_nav_buttons = {}
    nav_items = (
        ("recordings", "▤  Записи чата"),
        ("app", "T  Приложение"),
        ("accounts", "@  Аккаунты"),
        ("recording", "●  Запись"),
        ("auth", "↗  Авторизация"),
    )
    for key, label in nav_items:
        button = QToolButton()
        button.setObjectName("SettingsNavButton")
        button.setText(label)
        button.setCheckable(True)
        button.setAutoExclusive(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(40)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.clicked.connect(
            lambda checked=False, k=key: settings_stack.setCurrentWidget(window.settings_pages[k])
        )
        menu_layout.addWidget(button)
        window.settings_nav_buttons[key] = button
    menu_layout.addStretch(1)
    window.settings_nav_buttons["recordings"].setChecked(True)

    content = QHBoxLayout()
    content.setContentsMargins(0, 0, 0, 0)
    content.setSpacing(8)
    content.addWidget(menu)
    content.addWidget(settings_stack, 1)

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
    panel.setMinimumWidth(320)
    lay = QVBoxLayout(panel)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    lay.addLayout(content, 1)
    lay.addLayout(actions)
    return panel
