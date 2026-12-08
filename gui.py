"""Простое окно на tkinter для управления Twitch-ботом.  Запуск: python gui.py"""

import os
import re
import sys
import time
import queue
import logging
import subprocess
import webbrowser
import multiprocessing as mp
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText

try:
    import bot_core
except ImportError as exc:  # не хватает библиотек - показываем понятное окно, а не traceback
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror(
        "Не удалось загрузить bot_core",
        f"{exc}\n\nУстановите зависимости:\n"
        "pip install twitchio asqlite aiohttp python-dotenv",
    )
    sys.exit(1)

TEXT_FIELDS = [
    # (ключ в .env, подпись, это секрет?, кнопка выбора папки?)
    ("TWITCH_CLIENT_ID", "Client ID", False, False),
    ("TWITCH_CLIENT_SECRET", "Client Secret", True, False),
    ("TWITCH_BOT_ID", "ID или логин бота", False, False),
    ("TWITCH_OWNER_ID", "ID или логин владельца", False, False),
    ("TWITCH_RECORDINGS_DIR", "Папка записей", False, True),
    ("TWITCH_AUTH_BASE", "OAuth-адрес", False, False),
]

NUMBER_FIELDS = [
    # (ключ в .env, подпись, минимум, максимум)
    ("TWITCH_STREAM_POLL_SEC", "Опрос эфира, сек", 10, 3600),
    ("TWITCH_MAX_LOG_AGE_DAYS", "Хранить логи, дней (0 = всегда)", 0, 3650),
]

STATUS_VIEW = {
    "running": ("Запущен", "#1a7f37"),
    "stopping": ("Останавливается...", "#b26a00"),
    "stopped": ("Остановлен", "#666666"),
}

CLOSE_TIMEOUT_SEC = bot_core.STOP_GRACE_SEC + 5
URL_RE = re.compile(r"https?://\S+")


def _enable_dpi_awareness():
    """На Windows убирает «мыльный» интерфейс на экранах с масштабом > 100%."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


class App(tk.Tk):
    MAX_LOG_LINES = 2000

    def __init__(self):
        super().__init__()
        self.title("Twitch Chat Recorder")
        self.geometry("880x720")
        self.minsize(660, 540)

        self.runner = bot_core.BotRunner()
        self.vars = {}
        self.entries = {}
        self.show_vars = {}
        self.action_widgets = []
        self._last_state = None
        self._closing = False
        self._close_deadline = 0.0

        self._build_ui()
        self._load_form()
        self._poll_logs()
        self._poll_status()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if not bot_core.ENV_PATH.exists():
            self._log_line(
                logging.INFO,
                f"Файл .env не найден. Заполните поля и нажмите «Сохранить в .env» "
                f"({bot_core.ENV_PATH}).",
            )

    # ---------- UI ----------

    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}

        form = ttk.LabelFrame(self, text="Настройки (.env)")
        form.pack(fill="x", padx=8, pady=(8, 4))
        form.columnconfigure(1, weight=1)

        row = 0
        for key, label, secret, is_dir in TEXT_FIELDS:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", **pad)
            var = tk.StringVar()
            entry = ttk.Entry(form, textvariable=var, show="•" if secret else "")
            entry.grid(row=row, column=1, sticky="ew", **pad)
            self.vars[key] = var
            self.entries[key] = entry

            if secret:
                show_var = tk.BooleanVar(value=False)
                self.show_vars[key] = show_var
                ttk.Checkbutton(
                    form,
                    text="показать",
                    variable=show_var,
                    command=lambda e=entry, v=show_var: e.config(show="" if v.get() else "•"),
                ).grid(row=row, column=2, **pad)
            elif is_dir:
                browse_btn = ttk.Button(
                    form, text="Обзор...", width=9, command=self._on_browse_dir
                )
                browse_btn.grid(row=row, column=2, **pad)
                self.action_widgets.append(browse_btn)
            row += 1

        # Числовые параметры (раньше их можно было менять только правкой .env)
        for key, label, lo, hi in NUMBER_FIELDS:
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", **pad)
            var = tk.StringVar()
            spin = ttk.Spinbox(form, from_=lo, to=hi, textvariable=var, width=8)
            spin.grid(row=row, column=1, sticky="w", **pad)
            self.vars[key] = var
            self.entries[key] = spin
            row += 1

        # Строка переключателей автоматизации
        opts_frame = ttk.Frame(form)
        opts_frame.grid(row=row, column=0, columnspan=3, sticky="w", **pad)

        self.auto_record_var = tk.BooleanVar(value=False)
        auto_rec_chk = ttk.Checkbutton(
            opts_frame,
            text="Автозапись чата при старте/остановке стрима",
            variable=self.auto_record_var,
        )
        auto_rec_chk.pack(side="left", padx=(0, 16))
        self.action_widgets.append(auto_rec_chk)

        self.auto_save_ids_var = tk.BooleanVar(value=True)
        auto_ids_chk = ttk.Checkbutton(
            opts_frame,
            text="Сохранять найденные по нику ID в .env",
            variable=self.auto_save_ids_var,
        )
        auto_ids_chk.pack(side="left")
        self.action_widgets.append(auto_ids_chk)

        controls = ttk.Frame(self)
        controls.pack(fill="x", padx=8, pady=4)

        self.save_btn = ttk.Button(controls, text="Сохранить в .env", command=self._on_save)
        self.save_btn.pack(side="left", padx=(0, 8))
        self.start_btn = ttk.Button(controls, text="Запустить бота", command=self._on_start)
        self.start_btn.pack(side="left", padx=(0, 8))
        self.stop_btn = ttk.Button(controls, text="Остановить бота", command=self._on_stop)
        self.stop_btn.pack(side="left", padx=(0, 8))
        self.open_btn = ttk.Button(controls, text="Папка записей", command=self._on_open_dir)
        self.open_btn.pack(side="left", padx=(0, 8))

        self.clear_btn = ttk.Button(controls, text="Очистить лог", command=self._on_clear_log)
        self.clear_btn.pack(side="right")

        status = ttk.Frame(self)
        status.pack(fill="x", padx=8, pady=4)
        ttk.Label(status, text="Бот:").pack(side="left")
        self.bot_status = ttk.Label(status, text="Остановлен", width=20)
        self.bot_status.pack(side="left", padx=(4, 16))
        ttk.Label(status, text="Запись:").pack(side="left")
        self.rec_status = ttk.Label(status, text="нет")
        self.rec_status.pack(side="left", padx=4)

        logframe = ttk.LabelFrame(self, text="Лог")
        logframe.pack(fill="both", expand=True, padx=8, pady=(4, 8))
        self.log = ScrolledText(logframe, height=12, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, padx=4, pady=4)
        self.log.tag_config("warning", foreground="#b26a00")
        self.log.tag_config("error", foreground="#c62828")
        # Ссылки (например, для авторизации бота) кликабельны; создаётся последним,
        # чтобы синий цвет перекрывал цвет предупреждения.
        self.log.tag_config("link", foreground="#1a5fb4", underline=True)
        self.log.tag_bind("link", "<Button-1>", self._on_link_click)
        self.log.tag_bind("link", "<Enter>", lambda e: self.log.config(cursor="hand2"))
        self.log.tag_bind("link", "<Leave>", lambda e: self.log.config(cursor=""))

        # Контекстное меню лога
        self.log_menu = tk.Menu(self.log, tearoff=0)
        self.log_menu.add_command(label="Копировать", command=lambda: self.log.event_generate("<<Copy>>"))
        self.log_menu.add_command(label="Выделить всё", command=self._select_all_log)
        self.log_menu.add_separator()
        self.log_menu.add_command(label="Очистить лог", command=self._on_clear_log)
        for seq in ("<Button-3>", "<Button-2>" if sys.platform == "darwin" else "<Control-Button-1>"):
            self.log.bind(seq, self._show_log_menu)

    # ---------- форма / .env ----------

    def _load_form(self):
        values = bot_core.load_env_values()
        for key, var in self.vars.items():
            val = values.get(key, "")
            # Если числовой ID ещё не заполнен, подставим сохранённый логин из .env
            if key == "TWITCH_BOT_ID" and not val:
                val = values.get("TWITCH_BOT_LOGIN", "")
            elif key == "TWITCH_OWNER_ID" and not val:
                val = values.get("TWITCH_OWNER_LOGIN", "")
            var.set(val)

        self.auto_record_var.set(
            bot_core.parse_bool(values.get("TWITCH_AUTO_RECORD", "false"), default=False)
        )
        self.auto_save_ids_var.set(
            bot_core.parse_bool(values.get("TWITCH_AUTO_SAVE_IDS", "true"), default=True)
        )

    @staticmethod
    def _sync_identity(merged, stored, id_key, login_key):
        """Приводит пару ID/логин к согласованному виду по тому, что введено в поле."""
        value = merged.get(id_key, "").strip()
        if not value:
            # Поле очистили - забываем и старый логин, иначе бот молча вернулся бы к нему.
            merged[id_key] = ""
            merged[login_key] = ""
        elif value.isdigit():
            merged[id_key] = value
            if value != stored.get(id_key, ""):
                merged[login_key] = ""  # ID сменили, прежний логин уже не относится к нему
        else:
            merged[login_key] = bot_core.normalize_login(value)
            merged[id_key] = ""

    def _form_values(self):
        # Берём текущие значения из .env, чтобы не затереть остальные поля
        merged = bot_core.load_env_values()
        stored = dict(merged)
        for key, var in self.vars.items():
            merged[key] = var.get().strip()

        self._sync_identity(merged, stored, "TWITCH_BOT_ID", "TWITCH_BOT_LOGIN")
        self._sync_identity(merged, stored, "TWITCH_OWNER_ID", "TWITCH_OWNER_LOGIN")

        merged["TWITCH_AUTO_RECORD"] = "true" if self.auto_record_var.get() else "false"
        merged["TWITCH_AUTO_SAVE_IDS"] = "true" if self.auto_save_ids_var.get() else "false"
        return merged

    def _on_browse_dir(self):
        current = self.vars["TWITCH_RECORDINGS_DIR"].get().strip()
        initial = current if current and os.path.isdir(current) else str(bot_core.BASE_DIR)
        chosen = filedialog.askdirectory(initialdir=initial, title="Выберите папку для логов чата")
        if chosen:
            self.vars["TWITCH_RECORDINGS_DIR"].set(chosen)

    def _on_open_dir(self):
        path = bot_core.Settings.from_values(self._form_values()).recordings_dir
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:
            messagebox.showerror("Ошибка", f"Не удалось открыть папку:\n{path}\n\n{exc}")

    def _on_save(self):
        try:
            bot_core.save_env_values(self._form_values())
        except OSError as exc:
            messagebox.showerror("Ошибка", f"Не удалось сохранить .env:\n{exc}")
            return
        self._log_line(logging.INFO, f"Настройки сохранены: {bot_core.ENV_PATH}")

    def _on_clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    # ---------- меню лога и ссылки ----------

    def _show_log_menu(self, event):
        self.log_menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _select_all_log(self):
        self.log.tag_add("sel", "1.0", "end-1c")

    def _on_link_click(self, event):
        index = self.log.index(f"@{event.x},{event.y}")
        span = self.log.tag_prevrange("link", f"{index}+1c")
        if span:
            webbrowser.open(self.log.get(*span))

    # ---------- запуск / остановка ----------

    def _on_start(self):
        values = self._form_values()
        settings = bot_core.Settings.from_values(values)
        missing = settings.missing()
        if missing:
            messagebox.showerror("Не хватает настроек", "Заполните: " + ", ".join(missing))
            return
        try:
            bot_core.save_env_values(values)
        except OSError as exc:
            messagebox.showerror("Ошибка", f"Не удалось сохранить .env:\n{exc}")
            return
        self.runner.start(settings)

    def _on_stop(self):
        self.runner.stop()

    def _on_close(self):
        if self._closing:  # повторный клик по крестику во время остановки
            return
        if self.runner.is_running:
            self._closing = True
            self.title("Останавливаю бота...")
            self.runner.stop()
            self._close_deadline = time.monotonic() + CLOSE_TIMEOUT_SEC
            self._wait_and_close()
        else:
            self.destroy()

    def _wait_and_close(self):
        if not self.runner.is_running:
            self.destroy()
        elif time.monotonic() > self._close_deadline:
            # Не даём окну «зависнуть» навсегда: добиваем процесс и выходим.
            self.runner.force_stop()
            self.runner.join(2.0)
            self.destroy()
        else:
            self.after(200, self._wait_and_close)

    # ---------- периодические обновления ----------

    def _poll_status(self):
        self.runner.reap()  # подчищает завершившийся процесс и пишет итог в лог

        state = self.runner.state
        text, color = STATUS_VIEW[state]
        self.bot_status.config(text=text, foreground=color)

        count = self.runner.recording_count
        if state == "running" and count:
            self.rec_status.config(text=f"активна (каналов: {count})", foreground="#c62828")
        else:
            self.rec_status.config(text="нет", foreground="#666666")

        if state != self._last_state:
            prev_state = self._last_state
            self._last_state = state
            idle = state == "stopped"
            self.start_btn.config(state="normal" if idle else "disabled")
            self.stop_btn.config(state="normal" if state == "running" else "disabled")
            self.save_btn.config(state="normal" if idle else "disabled")
            for entry in self.entries.values():
                entry.config(state="normal" if idle else "disabled")
            for widget in self.action_widgets:
                widget.config(state="normal" if idle else "disabled")

            # После остановки перечитываем .env, чтобы подтянуть автоопределённые ID в поля окна
            if idle and prev_state is not None and bot_core.ENV_PATH.exists():
                self._load_form()

        self.after(300, self._poll_status)

    def _poll_logs(self):
        try:
            for _ in range(300):  # не больше N строк за один тик
                level, text = bot_core.log_queue.get_nowait()
                self._log_line(level, text)
        except queue.Empty:
            pass
        self.after(100, self._poll_logs)

    def _log_line(self, level, text):
        tag = "error" if level >= logging.ERROR else "warning" if level >= logging.WARNING else ""
        at_bottom = self.log.yview()[1] >= 0.99

        self.log.config(state="normal")
        self._insert_with_links(text, tag)
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > self.MAX_LOG_LINES:
            self.log.delete("1.0", f"{lines - self.MAX_LOG_LINES}.0")
        self.log.config(state="disabled")

        if at_bottom:
            self.log.see("end")

    def _insert_with_links(self, text, tag):
        base = (tag,) if tag else ()
        pos = 0
        for match in URL_RE.finditer(text):
            url = match.group().rstrip(".,;)")
            if match.start() > pos:
                self.log.insert("end", text[pos:match.start()], base)
            self.log.insert("end", url, base + ("link",))
            pos = match.start() + len(url)
        if pos < len(text):
            self.log.insert("end", text[pos:], base)
        self.log.insert("end", "\n", base)


def main():
    mp.freeze_support()  # обязательно для PyInstaller: иначе spawn-процесс откроет ещё одно окно
    _enable_dpi_awareness()
    App().mainloop()


if __name__ == "__main__":
    main()
