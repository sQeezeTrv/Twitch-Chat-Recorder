from ._common import *
import sqlite3
from .theme import THEMES, QSS, ThemeSwitch, make_palette, palette_is_dark, system_is_dark, repolish, make_app_icon, arrow_images
from .animations import AnimatedStack, animate_widget_snapshot
from .workers import run_in_thread, lookup_logins, fetch_stream_info
from .helpers import open_path, reveal_in_explorer, muted_label
from .log_panel import LogPanel
from .recordings_panel import RecordingsPanel
from .settings_panel import build_settings_panel
from .dashboard import Dashboard
from .controllers.bot_controller import BotControlMixin
from .controllers.tray_controller import TrayMixin

# ==========================================
# ГЛАВНОЕ ОКНО
# ==========================================

class MainWindow(BotControlMixin, TrayMixin, QMainWindow):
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
        self._dashboard_timer = QTimer(self, interval=1000)
        self._dashboard_timer.timeout.connect(self._refresh_dashboard)
        self._dashboard_timer.start()
        self._viewer_timer = QTimer(self, interval=60000)
        self._viewer_timer.timeout.connect(self._request_viewer_count)
        self._viewer_pending = False
        self._viewer_info = None
        self._viewer_error = ""
        self._viewer_checked = False
        self._auth_status_cache = "Проверяем…"
        self._auth_status_checked_at = 0.0
        self._viewer_timer.start()
        self._poll_status()
        self._request_viewer_count()

        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(lambda *_: self._theme_mode == "system" and self.apply_theme())

        if not core.ENV_PATH.exists():
            core._gui_log(
                logging.INFO,
                f"Файл .env не найден. Откройте разделы настроек в боковой панели и нажмите «Сохранить» ({core.ENV_PATH}).",
            )

    # ---------- построение интерфейса ----------

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(10, 10, 10, 10)
        body_layout.setSpacing(10)

        self.tabs = QTabWidget()
        self.log_panel = LogPanel()
        self.rec_panel = RecordingsPanel()
        self.rec_panel.message.connect(lambda msg: self.statusBar().showMessage(msg, 4000))
        self.tabs.addTab(self.log_panel, "Лог")
        self.tabs.addTab(self.rec_panel, "Записи чата")

        self.settings_panel = self._build_settings_panel()
        self.content_stack = AnimatedStack()
        self.dashboard = Dashboard(self)
        self.content_stack.addWidget(self.dashboard)
        self.content_stack.addWidget(self.tabs)
        self.content_stack.addWidget(self.settings_panel)
        self.content_stack.setCurrentWidget(self.dashboard)

        self.sidebar = self._build_sidebar()
        body_layout.addWidget(self.sidebar)
        body_layout.addWidget(self.content_stack, 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self.rec_panel.show_requested.connect(
            lambda: (self.content_stack.setCurrentWidget(self.tabs),
                     self.tabs.setCurrentWidget(self.rec_panel), self._show_window())
        )

    def _build_sidebar(self) -> QWidget:
        rail = QFrame()
        rail.setObjectName("NavRail")
        rail.setMinimumWidth(58)
        rail.setMaximumWidth(58)
        rail.installEventFilter(self)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(6, 8, 6, 8)
        layout.setSpacing(6)
        self._nav_items = []

        def nav_button(glyph: str, label: str, tooltip: str, callback):
            button = QToolButton()
            button.setObjectName("NavButton")
            button.setText(f"{glyph}  {label}")
            button.setToolTip(tooltip)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setMinimumHeight(42)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.installEventFilter(self)
            button.clicked.connect(callback)
            layout.addWidget(button)
            self._nav_items.append((button, glyph, label))
            return button

        self.home_btn = nav_button("⌂", "Главная", "Обзор состояния приложения", self.show_dashboard)
        self.log_btn = nav_button("≡", "Лог", "Открыть журнал событий", self.show_log)
        self.records_btn = nav_button("▤", "Записи", "Открыть записи чата", self.show_recordings)
        layout.addSpacing(8)
        nav_button("T", "Приложение", "Настройки приложения Twitch",
                   lambda: self.show_settings_section("app"))
        nav_button("@", "Аккаунты", "Настройки аккаунтов и поиск ID",
                   lambda: self.show_settings_section("accounts"))
        nav_button("●", "Запись", "Параметры записи чата",
                   lambda: self.show_settings_section("recording"))
        nav_button("↗", "Авторизация", "OAuth авторизация Twitch",
                   lambda: self.show_settings_section("auth"))
        layout.addStretch(1)
        self._sidebar_expanded = False
        self._sidebar_animation = None
        self._sidebar_collapse_timer = QTimer(self, singleShot=True, interval=220)
        self._sidebar_collapse_timer.timeout.connect(self._collapse_sidebar_if_outside)
        self._update_sidebar_labels()
        return rail

    def eventFilter(self, watched, event) -> bool:
        # Qt may deliver events while __init__ is still building the sidebar,
        # and again while QObject wrappers are being torn down at application exit.
        if getattr(self, "_closing", True):
            return super().eventFilter(watched, event)

        sidebar = getattr(self, "sidebar", None)
        nav_items = getattr(self, "_nav_items", ())
        if watched is sidebar or any(watched is item[0] for item in nav_items):
            timer = getattr(self, "_sidebar_collapse_timer", None)
            if timer is None:
                return super().eventFilter(watched, event)
            try:
                if event.type() == QEvent.Type.Enter:
                    timer.stop()
                    self._set_sidebar_expanded(True)
                elif event.type() == QEvent.Type.Leave:
                    timer.start()
            except RuntimeError:
                # The underlying C++ QObject may already have been deleted by Qt.
                pass
        return super().eventFilter(watched, event)

    def _collapse_sidebar_if_outside(self) -> None:
        point = self.sidebar.mapFromGlobal(QCursor.pos())
        if not self.sidebar.rect().contains(point):
            self._set_sidebar_expanded(False)

    def _update_sidebar_labels(self) -> None:
        for button, glyph, label in self._nav_items:
            button.setText(f"{glyph}  {label}" if self._sidebar_expanded else glyph)

    def _set_sidebar_expanded(self, expanded: bool) -> None:
        if self._sidebar_expanded == expanded:
            return
        self._sidebar_expanded = expanded
        self._update_sidebar_labels()
        animation = self._sidebar_animation
        if animation is not None:
            animation.stop()
            animation.deleteLater()
        animation = QPropertyAnimation(self.sidebar, b"maximumWidth", self)
        animation.setDuration(190)
        animation.setStartValue(self.sidebar.maximumWidth())
        animation.setEndValue(184 if expanded else 58)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sidebar_animation = animation
        def cleanup():
            if self._sidebar_animation is animation:
                self._sidebar_animation = None
            animation.deleteLater()
        animation.finished.connect(cleanup)
        animation.start()

    def show_dashboard(self) -> None:
        self.content_stack.setCurrentWidget(self.dashboard)
        self._refresh_dashboard()

    def show_log(self) -> None:
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.log_panel)

    def show_recordings(self) -> None:
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.rec_panel)
        self.rec_panel.refresh()

    def show_settings_section(self, key: str) -> None:
        page = self.settings_pages.get(key)
        if page is None:
            return
        self.content_stack.setCurrentWidget(self.settings_panel)
        self.settings_stack.setCurrentWidget(page)

    def _refresh_dashboard(self) -> None:
        if not hasattr(self, "dashboard"):
            return
        settings = core.Settings.from_values(self._form_values())
        missing = settings.missing()
        state = self.runner.state
        uptime = "—"
        if state == "running" and self._started_at is not None:
            seconds = max(0, int(time.monotonic() - self._started_at))
            hours, rem = divmod(seconds, 3600)
            uptime = f"{hours:02d}:{rem // 60:02d}:{rem % 60:02d}"
        self.dashboard.update_data(
            state=state, uptime=uptime, recording_count=self._last_rec,
            files_count=len(self.rec_panel._all_files), setup_ready=not missing,
            account=settings.owner_login or settings.owner_id or "Не указан",
            auth_text=self._auth_status_text(settings),
            viewer_text=self._viewer_display_text(),
            recent=list(self.log_panel._entries)[-5:],
        )

    def _auth_status_text(self, settings) -> str:
        if time.monotonic() - self._auth_status_checked_at < 5:
            return self._auth_status_cache
        if not settings.bot_id.isdigit() or not settings.owner_id.isdigit():
            self._auth_status_cache = "Укажи ID бота и канала"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        if not core.DB_PATH.exists():
            self._auth_status_cache = "Токены ещё не сохранены"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        try:
            uri = core.DB_PATH.as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=0.2) as connection:
                rows = connection.execute("SELECT user_id FROM tokens").fetchall()
            token_ids = {str(row[0]) for row in rows}
        except (sqlite3.Error, OSError):
            self._auth_status_cache = "База токенов недоступна"
            self._auth_status_checked_at = time.monotonic()
            return self._auth_status_cache
        bot_ok = settings.bot_id in token_ids
        owner_ok = settings.owner_id in token_ids
        if bot_ok and owner_ok:
            result = "Бот и владелец подключены"
        elif bot_ok:
            result = "Бот подключён · владелец не авторизован"
        elif owner_ok:
            result = "Владелец подключён · бот не авторизован"
        else:
            result = "Токены не найдены"
        self._auth_status_cache = result
        self._auth_status_checked_at = time.monotonic()
        return result

    def _viewer_display_text(self) -> str:
        settings = core.Settings.from_values(self._form_values())
        if not settings.client_id or not settings.client_secret:
            return "Настрой Client ID и Secret"
        if not settings.owner_id:
            return "Укажи ID или логин канала"
        if self._viewer_info is not None:
            return f'{self._viewer_info["viewer_count"]:,}'.replace(",", " ")
        if self._viewer_checked:
            return "Не в эфире"
        if self._viewer_error:
            return "Нет данных"
        return "Загрузка…" if self._viewer_pending else "Ожидание…"

    def _request_viewer_count(self) -> None:
        if self._viewer_pending:
            return
        settings = core.Settings.from_values(self._form_values())
        if not settings.client_id or not settings.client_secret or not settings.owner_id:
            self._viewer_info = None
            self._viewer_error = ""
            self._refresh_dashboard()
            return
        self._viewer_pending = True
        self._viewer_checked = False
        self._viewer_info = None
        self._viewer_error = ""
        self._refresh_dashboard()
        run_in_thread(
            fetch_stream_info, settings.client_id, settings.client_secret, settings.owner_id,
            on_done=self._viewer_count_done, on_fail=self._viewer_count_failed,
        )

    def _viewer_count_done(self, info) -> None:
        self._viewer_pending = False
        self._viewer_info = info
        self._viewer_error = ""
        self._viewer_checked = True
        self._refresh_dashboard()

    def _viewer_count_failed(self, error: str) -> None:
        self._viewer_pending = False
        self._viewer_info = None
        self._viewer_error = error
        self._viewer_checked = False
        self._refresh_dashboard()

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

        self.theme_switch = ThemeSwitch("Тёмная тема")
        self.theme_switch.setObjectName("ThemeSwitch")
        self.theme_switch.setToolTip("Переключить светлую и тёмную тему")
        self.theme_switch.toggled.connect(
            lambda enabled: self.set_theme_mode("dark" if enabled else "light")
        )
        h.addSpacing(8)
        h.addWidget(self.theme_switch)
        return header

    def _build_settings_panel(self) -> QWidget:
        return build_settings_panel(self)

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
        action(m, "Следовать теме системы", self.use_system_theme)
        action(m, "Переключить тему", self.toggle_theme, "Ctrl+T")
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

    # ---------- тема ----------

    def _effective_theme(self) -> str:
        if self._theme_mode in THEMES:
            return self._theme_mode
        return "dark" if system_is_dark(self._system_dark_fallback) else "light"

    def apply_theme(self) -> None:
        name = self._effective_theme()
        previous_name = getattr(self, "_applied_theme", None)
        snapshot = self.grab() if previous_name is not None and previous_name != name and self.isVisible() else None

        self._tokens = THEMES[name]
        app = QApplication.instance()
        app.setPalette(make_palette(self._tokens))
        app.setStyleSheet(QSS.substitute(self._tokens, **arrow_images(self._tokens["muted"])))
        self.log_panel.set_tokens(self._tokens)
        self.rec_panel.set_tokens(self._tokens)
        self.dashboard.set_tokens(self._tokens)
        self.theme_switch.setCheckedAnimated(name == "dark")
        self.theme_switch.setToolTip(
            "Тёмная тема включена" if name == "dark" else "Светлая тема включена"
        )
        self._applied_theme = name

        if snapshot is not None:
            animate_widget_snapshot(self, snapshot, 230)

    def set_theme_mode(self, mode: str) -> None:
        self._theme_mode = mode
        self.qs.setValue("theme", mode)
        self.apply_theme()

    def toggle_theme(self) -> None:
        self.set_theme_mode("light" if self._effective_theme() == "dark" else "dark")

    def use_system_theme(self) -> None:
        """Вернуться к автоматическому следованию цветовой схеме ОС."""
        self.set_theme_mode("system")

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
            self._request_viewer_count()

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
        self.content_stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentWidget(self.log_panel)
        self.log_panel.focus_search()

    def _restore_window_state(self) -> None:
        geometry = self.qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def _persist_window_state(self) -> None:
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("sidebar_expanded", self._sidebar_expanded)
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


