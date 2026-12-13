from ._common import *
from .theme import THEMES, QSS, make_palette, palette_is_dark, system_is_dark, repolish, make_app_icon, arrow_images
from .workers import run_in_thread, lookup_logins
from .helpers import human_size, path_key, open_path, reveal_in_explorer, muted_label, ElidedLabel, make_card, make_form
from .log_panel import LogPanel
from .badges import badges
from .chat_viewer import ChatReader, ChatReaderWindow
from .recordings_panel import RecordingsPanel

# ==========================================
# ГЛАВНОЕ ОКНО
# ==========================================

class MainWindow(QMainWindow):
    def __init__(self, system_dark_fallback: bool):
        super().__init__()
        self.qs = QSettings(ORG_NAME, "gui")
        self.runner = service.BotService()  # бот живёт, пока живёт процесс, а не окно
        self.autostart = service.Autostart(APP_NAME)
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
        self._tray_hint_shown = bool(self.qs.value("tray_hint_shown", False, type=bool))
        self._tray_attempts = 0
        self._last_pending = -1
        self._session_ending = False
        self._pending_hide = False
        self._last_tip = None
        self._loading = False
        self._dirty = False

        self.setWindowIcon(self._icon_idle)
        self.resize(1120, 760)
        self.setMinimumSize(940, 580)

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

        if not core.ENV_PATH.exists():
            core._gui_log(
                logging.INFO,
                f"Файл .env не найден. Заполните настройки слева и нажмите «Сохранить» ({core.ENV_PATH}).",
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

        env_label = muted_label(f".env: {core.ENV_PATH}")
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

        # Ручной старт/стоп записи (то же, что !rec в чате): работает, пока бот запущен.
        self.rec_start_btn = QPushButton("● Запись")
        self.rec_start_btn.setToolTip("Начать запись чата канала владельца (F6)")
        self.rec_start_btn.clicked.connect(lambda: self._send_rec_command("start"))
        self.rec_stop_btn = QPushButton("■ Стоп записи")
        self.rec_stop_btn.setProperty("kind", "danger")
        self.rec_stop_btn.setToolTip("Остановить запись и посчитать хэши (Shift+F6)")
        self.rec_stop_btn.clicked.connect(lambda: self._send_rec_command("stop"))
        for b in (self.rec_start_btn, self.rec_stop_btn):
            b.setEnabled(False)
            h.addWidget(b)
        h.addSpacing(6)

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
        action(m, "Папка программы", lambda: open_path(core.BASE_DIR))
        action(m, "Папка записей", self.rec_panel.open_folder)
        m.addSeparator()
        action(m, "Выход", self.quit_app, "Ctrl+Q")

        m = mb.addMenu("Бот")
        self.act_start = action(m, "Запустить", self._on_start, "F5")
        self.act_stop = action(m, "Остановить", self._on_stop, "Shift+F5")
        self.act_force = action(m, "Остановить принудительно", self._on_force_stop)
        m.addSeparator()
        self.act_rec_start = action(m, "Начать запись чата", lambda: self._send_rec_command("start"), "F6")
        self.act_rec_stop = action(m, "Остановить запись чата", lambda: self._send_rec_command("stop"), "Shift+F6")
        self.act_rec_start.setEnabled(False)
        self.act_rec_stop.setEnabled(False)
        m.addSeparator()
        self.act_auth_bot = action(m, "Авторизовать бота…", lambda: self._open_auth(core.BOT_SCOPES))
        self.act_auth_owner = action(m, "Авторизовать владельца…", lambda: self._open_auth(core.OWNER_SCOPES))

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
        action(m, "Поиск по логу", self._focus_log_search, "Ctrl+F")
        action(m, "Очистить лог", self.log_panel.clear, "Ctrl+L")
        action(m, "Открыть файл лога (bot.log)", self._open_log_file)

        m = mb.addMenu("Фон")
        self.act_tray = action(m, "Работать в фоне при закрытии окна", self._save_prefs, checkable=True)
        self.act_notify = action(m, "Уведомления в трее", self._save_prefs, checkable=True)
        m.addSeparator()
        self.act_autorestart = action(m, "Перезапускать бота после сбоя", self._save_prefs, checkable=True)
        self.act_autostart_bot = action(m, "Запускать бота при старте программы", self._save_prefs, checkable=True)
        self.act_autostart_os = action(m, "Запускать программу вместе с системой", self._toggle_autostart,
                                       checkable=True)
        m.addSeparator()
        self.act_hide = action(m, "Свернуть в фон", self._hide_to_background, "Ctrl+H")

        m = mb.addMenu("Справка")
        action(m, "Twitch Developer Console", lambda: QDesktopServices.openUrl(QUrl("https://dev.twitch.tv/console/apps")))
        action(m, "О программе", self._about)

    def _build_tray(self) -> None:
        self.tray = None
        # Выходом управляем сами: закрытие окна != выход из программы.
        QApplication.instance().setQuitOnLastWindowClosed(False)

        self.act_tray.setChecked(self.qs.value("run_in_background", True, type=bool))
        self.act_notify.setChecked(self.qs.value("notify", True, type=bool))
        self.act_autorestart.setChecked(self.qs.value("auto_restart", True, type=bool))
        self.act_autostart_bot.setChecked(self.qs.value("autostart_bot", False, type=bool))
        self.runner.auto_restart = self.act_autorestart.isChecked()
        if self.autostart.supported:
            self.act_autostart_os.setChecked(self.autostart.is_enabled())
            self.autostart.refresh()  # программу могли перенести - обновим путь
        else:
            self.act_autostart_os.setEnabled(False)

        self._try_create_tray()

    def _try_create_tray(self) -> None:
        """В Linux панель с треем при автозапуске может подняться позже программы -
        пробуем ещё минуту. Пока трея нет, окно при закрытии сворачивается в панель задач."""
        if self.tray is not None:
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self._tray_attempts += 1
            if self._tray_attempts == 1:
                core._gui_log(logging.INFO, "Системный трей пока недоступен - при закрытии окно "
                                                "свернётся в панель задач. (GNOME: нужно расширение AppIndicator.)")
            if self._tray_attempts <= 30:
                QTimer.singleShot(2000, self._try_create_tray)
            return

        self.tray = QSystemTrayIcon(self._icon_rec if self._last_rec else self._icon_idle, self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu(self)
        self.tray_status = menu.addAction(APP_NAME)
        self.tray_status.setEnabled(False)
        menu.addSeparator()
        self.tray_toggle = menu.addAction("Показать окно", self._toggle_window)
        menu.addSeparator()
        menu.addAction(self.act_start)
        menu.addAction(self.act_stop)
        menu.addSeparator()
        menu.addAction(self.act_rec_start)
        menu.addAction(self.act_rec_stop)
        menu.addSeparator()
        menu.addAction("Папка записей", self.rec_panel.open_folder)
        menu.addAction("Файл лога", self._open_log_file)
        menu.addAction(self.act_autorestart)
        menu.addSeparator()
        menu.addAction("Выход", self.quit_app)
        menu.aboutToShow.connect(self._update_tray_menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._show_window)
        self.tray.show()
        self._update_tray_tooltip()
        if self._tray_attempts:
            core._gui_log(logging.INFO, "Системный трей появился - значок программы добавлен.")
        if self._pending_hide and self.isMinimized():
            self._pending_hide = False
            self.hide()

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
            values = core.load_env_values()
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
                    box.setValue(int(values.get(key) or core.ENV_DEFAULTS[key]))
                except ValueError:
                    box.setValue(int(core.ENV_DEFAULTS[key]))
            self.auto_rec_chk.setChecked(core.parse_bool(values.get("TWITCH_AUTO_RECORD", "false"), False))
            self.auto_ids_chk.setChecked(core.parse_bool(values.get("TWITCH_AUTO_SAVE_IDS", "true"), True))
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
            merged[login_key] = core.normalize_login(value)
            merged[id_key] = ""

    def _form_values(self) -> dict:
        merged = core.load_env_values()  # чтобы не затереть поля, которых нет в окне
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
        return core.Settings.from_values(self._form_values()).recordings_dir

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
            core.save_env_values(values)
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
            core._gui_log(logging.INFO, f"Настройки сохранены: {core.ENV_PATH}")
            self.rec_panel.set_dir(self._recordings_dir())

    def _on_browse_dir(self) -> None:
        current = self._recordings_dir()
        initial = str(current if current.is_dir() else core.BASE_DIR)
        chosen = QFileDialog.getExistingDirectory(self, "Папка для логов чата", initial)
        if chosen:
            self.edits["TWITCH_RECORDINGS_DIR"].setText(chosen)
            self.rec_panel.set_dir(self._recordings_dir())

    def _open_env(self) -> None:
        if not core.ENV_PATH.exists():
            QMessageBox.information(self, ".env", "Файла .env ещё нет - сначала сохраните настройки.")
            return
        if not open_path(core.ENV_PATH):
            reveal_in_explorer(core.ENV_PATH)

    # ---------- поиск ID по нику ----------

    def _on_lookup(self) -> None:
        values = self._form_values()
        cid, secret = values["TWITCH_CLIENT_ID"], values["TWITCH_CLIENT_SECRET"]
        if not cid or not secret:
            QMessageBox.information(self, "Проверка ников", "Для запроса к Twitch нужны Client ID и Client Secret.")
            return
        roles = [("Бот", self.edits["TWITCH_BOT_ID"].text().strip()),
                 ("Владелец", self.edits["TWITCH_OWNER_ID"].text().strip())]
        logins = [core.normalize_login(v) for _, v in roles if v and not v.isdigit()]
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
                login = core.normalize_login(value)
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

    def _on_start(self, interactive: bool = True) -> None:
        if self.runner.state != "stopped":
            return
        values = self._form_values()
        settings = core.Settings.from_values(values)
        missing = settings.missing()
        self._highlight_missing(missing)
        if missing:
            if interactive:
                QMessageBox.warning(self, "Не хватает настроек", "Заполните:\n• " + "\n• ".join(missing))
            else:
                core._gui_log(logging.WARNING, "Автостарт бота пропущен - не хватает настроек: "
                                                   + ", ".join(missing))
                self._notify("Бот не запущен", "Не хватает настроек - откройте окно программы.",
                             QSystemTrayIcon.MessageIcon.Warning)
            return
        if not self._save_env(values):
            return
        self._stop_requested = False
        if self.runner.start(settings):
            self.tabs.setCurrentWidget(self.log_panel)
            self._poll_status()

    def _on_stop(self) -> None:
        if self.runner.cancel_restart():
            self._poll_status()
            return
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

    def _send_rec_command(self, command: str) -> None:
        """Кнопки «Запись» / «Стоп записи»: команда уходит боту через папку control."""
        if self.runner.state != "running":
            return
        try:
            core.send_control_command(command)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось отправить команду боту:\n{exc}")
            return
        self.statusBar().showMessage(
            "Команда «начать запись» отправлена боту…" if command == "start"
            else "Команда «остановить запись» отправлена боту…", 3000)

    def _update_rec_buttons(self) -> None:
        running = self.runner.state == "running"
        for w in (self.rec_start_btn, self.act_rec_start):
            w.setEnabled(running)
        for w in (self.rec_stop_btn, self.act_rec_stop):
            w.setEnabled(running and self._last_rec > 0)

    def _open_auth(self, scopes: str) -> None:
        if self.runner.state != "running":
            return
        base = core.Settings.from_values(self._form_values()).auth_base
        QDesktopServices.openUrl(QUrl(f"{base}?scopes={quote(scopes, safe=':')}&force_verify=true"))

    # ---------- периодические обновления ----------

    def _drain_logs(self) -> None:
        for _ in range(300):  # не больше N строк за один тик, чтобы окно не подвисало
            try:
                level, text = core.log_queue.get_nowait()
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

        pending = self.runner.restart_in if self.runner.restart_pending else -1
        if pending != self._last_pending:
            was_pending, self._last_pending = self._last_pending >= 0, pending
            if pending >= 0:
                self.state_pill.setText(f"● Перезапуск через {pending} с")
                self.state_pill.setProperty("state", "waiting")
                repolish(self.state_pill)
            elif was_pending:  # перезапуск отменён - вернуть обычную подпись состояния
                self.state_pill.setText(STATE_TEXT[state])
                self.state_pill.setProperty("state", state)
                repolish(self.state_pill)
            self.stop_btn.setEnabled(state == "running" or pending >= 0)
            self.act_stop.setEnabled(state == "running" or pending >= 0)
            self.stop_btn.setText("■  Отменить перезапуск" if pending >= 0 else "■  Остановить")

        if state == "running" and self._started_at is not None:
            up = int(time.monotonic() - self._started_at)
            h, rem = divmod(up, 3600)
            self.uptime_label.setText(f"в работе {h:02d}:{rem // 60:02d}:{rem % 60:02d}")
        else:
            self.uptime_label.setText("")
        self._update_tray_tooltip()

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
        self.stop_btn.setText("■  Остановить")
        self.act_stop.setEnabled(running)
        self.act_force.setEnabled(not idle)
        for w in (self.auth_bot_btn, self.auth_owner_btn, self.act_auth_bot, self.act_auth_owner):
            w.setEnabled(running)
        self._update_rec_buttons()

        self.state_pill.setText(STATE_TEXT[state])
        self.state_pill.setProperty("state", state)
        repolish(self.state_pill)

        if running and prev != "running":
            self._started_at = time.monotonic()
        if idle:
            self._started_at = None
            if prev is not None:
                if not self._stop_requested and not self._closing:
                    extra = (f" Автоперезапуск через {self.runner.restart_in} с."
                             if self.runner.restart_pending else "")
                    self._notify("Бот остановился", "Процесс бота завершился сам - подробности в логе." + extra,
                                 QSystemTrayIcon.MessageIcon.Warning)
                self._stop_requested = False
                self.rec_panel.clear_active()
                # Подтягиваем в поля ID, которые бот мог автоопределить и записать в .env
                if core.ENV_PATH.exists():
                    self._load_form()
        self._last_pending = -1  # пересчитать подпись «перезапуск через…» на следующем тике
        self._update_tray_tooltip()
        self._update_title()

    def _apply_rec(self, prev: int, count: int) -> None:
        self.rec_pill.setVisible(count > 0)
        self.rec_pill.setText("● REC" if count == 1 else f"● REC × {count}")
        self._update_rec_buttons()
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
            self._toggle_window()

    def _window_shown(self) -> bool:
        return self.isVisible() and not self.isMinimized()

    def _toggle_window(self) -> None:
        if self._window_shown():
            self._hide_to_background()
        else:
            self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_to_background(self) -> None:
        """Убрать окно, оставив бота работать: в трей, а если трея нет - в панель задач."""
        self._persist_window_state()
        if self.tray is not None and self.tray.isVisible():
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.qs.setValue("tray_hint_shown", True)
                self._notify(APP_NAME, "Программа работает в фоне. Окно - по клику на значок, "
                                       "выход - через меню значка.")
        else:
            self._pending_hide = True  # трей появится позже - тогда уберём и из панели задач
            self.showMinimized()
            self.statusBar().showMessage("Трей недоступен - окно свёрнуто, бот продолжает работать.", 6000)

    def _update_tray_menu(self) -> None:
        if self.tray is None:
            return
        self.tray_toggle.setText("Скрыть окно" if self._window_shown() else "Показать окно")
        self.tray_status.setText(self._status_line())

    def _status_line(self) -> str:
        state = self.runner.state
        if state == "stopped" and self.runner.restart_pending:
            text = f"Перезапуск через {self.runner.restart_in} с"
        else:
            text = STATE_TEXT[state][2:]
        if state == "running" and self._started_at is not None:
            up = int(time.monotonic() - self._started_at)
            text += f" · {up // 3600:02d}:{up % 3600 // 60:02d}"
        if self._last_rec:
            text += f" · REC × {self._last_rec}" if self._last_rec > 1 else " · REC"
        return text

    def _update_tray_tooltip(self) -> None:
        if self.tray is None:
            return
        tip = f"{APP_NAME}\n{self._status_line()}"
        if tip != self._last_tip:
            self._last_tip = tip
            self.tray.setToolTip(tip)

    def _save_prefs(self) -> None:
        self.qs.setValue("run_in_background", self.act_tray.isChecked())
        self.qs.setValue("notify", self.act_notify.isChecked())
        self.qs.setValue("auto_restart", self.act_autorestart.isChecked())
        self.qs.setValue("autostart_bot", self.act_autostart_bot.isChecked())
        self.runner.auto_restart = self.act_autorestart.isChecked()
        if not self.runner.auto_restart:
            self.runner.cancel_restart()

    def _toggle_autostart(self) -> None:
        want = self.act_autostart_os.isChecked()
        try:
            self.autostart.set_enabled(want)
        except OSError as exc:
            self.act_autostart_os.setChecked(not want)
            QMessageBox.warning(self, "Автозапуск", f"Не удалось изменить автозапуск:\n{exc}")
            return
        if want:
            core._gui_log(logging.INFO, "Автозапуск включён: " + " ".join(self.autostart.command()))
            if not self.act_autostart_bot.isChecked():
                answer = QMessageBox.question(
                    self, "Автозапуск",
                    "Программа будет запускаться свёрнутой в трей при входе в систему.\n\n"
                    "Сразу запускать и бота?",
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.act_autostart_bot.setChecked(True)
                    self._save_prefs()
        else:
            core._gui_log(logging.INFO, "Автозапуск выключен.")

    def _open_log_file(self) -> None:
        log_file = core.Settings.from_values(self._form_values()).log_file
        if log_file is None:
            QMessageBox.information(self, "Лог", "Запись лога в файл выключена (TWITCH_LOG_FILE=off).")
        elif not log_file.exists():
            QMessageBox.information(self, "Лог", f"Файла лога ещё нет:\n{log_file}")
        elif not open_path(log_file):
            reveal_in_explorer(log_file)

    def on_instance_message(self, message: str) -> None:
        """Программу запустили ещё раз - показываем уже открытое окно."""
        if message.startswith("show"):
            self._show_window()
        if "--start" in message.split():
            self._on_start(interactive=False)

    def on_session_end(self, *_args) -> None:
        """Выход из системы / выключение: успеть закрыть файлы записей и посчитать хэши."""
        if self._session_ending:
            return
        self._session_ending = True
        self._quit_requested = True
        self._stop_requested = True
        self._persist_window_state()
        self.runner.shutdown(timeout=8.0)  # Windows даёт ~5-20 с, Linux-сеансы - похоже

    def request_quit(self) -> None:
        """Выход без вопросов (сигнал ОС, Ctrl+C в терминале)."""
        self._session_ending = True
        self.quit_app()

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
        if self.runner.is_running and not self._session_ending and not self._closing:
            rec = f"\n\nСейчас идёт запись чата ({self._last_rec}) - файлы будут закрыты." if self._last_rec else ""
            if not self._window_shown():
                self._show_window()
            answer = QMessageBox.question(
                self, "Выход",
                "Бот работает. Остановить бота и выйти из программы?" + rec
                + ("\n\nЧтобы бот продолжил работу, просто закройте окно." if self.act_tray.isChecked() else ""),
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._quit_requested = True
        self.runner.cancel_restart()
        self.close()

    def closeEvent(self, event) -> None:
        app = QGuiApplication.instance()
        saving_session = bool(app and app.isSavingSession())
        if self.act_tray.isChecked() and not self._quit_requested and not saving_session:
            event.ignore()
            self._hide_to_background()
            return

        if self.runner.is_running and not self._force_exit:
            event.ignore()
            if not self._closing:
                self._closing = True
                self._quit_requested = True
                self._stop_requested = True
                self.setWindowTitle("Останавливаю бота…")
                self.runner.stop()
                self._close_deadline = time.monotonic() + core.STOP_GRACE_SEC + 5
                QTimer.singleShot(200, self._wait_and_close)
            return

        self._persist_window_state()
        self.rec_panel.close_windows()
        if self.tray:
            self.tray.hide()
        self.runner.cancel_restart()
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
            f"Папка программы:<br>{html.escape(str(core.BASE_DIR))}",
        )


