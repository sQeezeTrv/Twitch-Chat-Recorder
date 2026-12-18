"""Interactive terminal interface for Twitch Chat Recorder.

Run with: python -m tui
"""
from __future__ import annotations

try:
    import curses
except ImportError:  # stock Windows Python
    curses = None
import logging
import multiprocessing as mp
import os
import sys
import time
from collections import deque
from pathlib import Path

import core
from core.service import BotService, InstanceLock, prepare_process

APP_TITLE = "Twitch Chat Recorder — TUI"
MAX_LOG_LINES = 500


def _format_uptime(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}ч {minutes:02}м {secs:02}с"
    if minutes:
        return f"{minutes}м {secs:02}с"
    return f"{secs}с"


def _recording_files(directory: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in directory.glob("*.txt") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return []


class TerminalApp:
    def __init__(self, stdscr, service: BotService):
        self.stdscr = stdscr
        self.service = service
        self.logs: deque[tuple[int, str]] = deque(maxlen=MAX_LOG_LINES)
        self.started_at: float | None = None
        self.view = "dashboard"
        self.scroll = 0
        self.message = "F1 — помощь  |  S — запуск/остановка  |  R — запись  |  Q — выход"
        self.settings = core.Settings.from_values(core.load_env_values())
        self._configure_terminal()

    def _configure_terminal(self) -> None:
        self.stdscr.keypad(True)
        self.stdscr.timeout(250)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if curses.has_colors():
            try:
                curses.start_color()
                curses.use_default_colors()
                curses.init_pair(1, curses.COLOR_GREEN, -1)
                curses.init_pair(2, curses.COLOR_YELLOW, -1)
                curses.init_pair(3, curses.COLOR_RED, -1)
                curses.init_pair(4, curses.COLOR_CYAN, -1)
            except curses.error:
                pass

    def run(self) -> None:
        while True:
            self.service.reap()
            self._collect_logs()
            self._draw()
            key = self.stdscr.getch()
            if key in (ord("q"), ord("Q")):
                break
            if key in (ord("s"), ord("S")):
                self._toggle_bot()
            elif key in (ord("r"), ord("R")):
                self._send_recording_command("start")
            elif key in (ord("t"), ord("T")):
                self._send_recording_command("stop")
            elif key in (ord("l"), ord("L")):
                self.view = "logs" if self.view != "logs" else "dashboard"
                self.scroll = 0
            elif key in (ord("f"), ord("F"), curses.KEY_F1):
                self.view = "help" if self.view != "help" else "dashboard"
            elif key in (ord("d"), ord("D")):
                self.view = "recordings" if self.view != "recordings" else "dashboard"
                self.scroll = 0
            elif key == curses.KEY_UP:
                self.scroll = max(0, self.scroll - 1)
            elif key == curses.KEY_DOWN:
                self.scroll += 1
            elif key in (ord("c"), ord("C")) and self.view == "logs":
                self.logs.clear()
                self.message = "Локальный список сообщений очищен."
            elif key in (ord("h"), ord("H")):
                self.view = "dashboard"
                self.scroll = 0

    def _collect_logs(self) -> None:
        while True:
            try:
                level, message = core.log_queue.get_nowait()
            except Exception:
                break
            self.logs.append((level, message))

    def _toggle_bot(self) -> None:
        if self.service.is_running:
            self.service.stop()
            self.message = "Запрошена мягкая остановка бота…"
            return
        self.settings = core.Settings.from_values(core.load_env_values())
        missing = self.settings.missing()
        if missing:
            self.message = "Не хватает настроек: " + ", ".join(missing)
            return
        if self.service.start(self.settings):
            self.started_at = time.monotonic()
            self.message = "Запуск бота…"
        else:
            self.message = "Не удалось запустить процесс. Проверьте лог."

    def _send_recording_command(self, command: str) -> None:
        if not self.service.is_running:
            self.message = "Сначала запустите бота."
            return
        # The same file-based command channel is used by the GUI.
        core.send_control_command(command)
        self.message = "Команда начала записи отправлена." if command == "start" else "Команда остановки записи отправлена."

    def _draw(self) -> None:
        self.stdscr.erase()
        height, width = self.stdscr.getmaxyx()
        if height < 18 or width < 55:
            self._put(0, 0, "Увеличьте размер терминала (минимум 55×18).", 2)
            self.stdscr.refresh()
            return

        self._put(0, 2, APP_TITLE, self._color(4) | curses.A_BOLD)
        self._put(1, 2, "─" * (width - 4), 0)
        if self.view == "logs":
            self._draw_logs(height, width)
        elif self.view == "recordings":
            self._draw_recordings(height, width)
        elif self.view == "help":
            self._draw_help()
        else:
            self._draw_dashboard(height, width)
        self._put(height - 2, 2, self.message, 2)
        self._put(height - 1, 2, "F1 Помощь  D Записи  L Лог  S Бот  R Старт записи  T Стоп записи  Q Выход", 4)
        self.stdscr.refresh()

    def _draw_dashboard(self, height: int, width: int) -> None:
        running = self.service.is_running
        state = "РАБОТАЕТ" if running else ("ОЖИДАНИЕ ПЕРЕЗАПУСКА" if self.service.restart_pending else "ОСТАНОВЛЕН")
        color = 1 if running else 2
        self._put(3, 3, f"Состояние: {state}", self._color(color) | curses.A_BOLD)
        self._put(4, 3, f"Процесс: {'активен' if running else 'не запущен'}")
        self._put(5, 3, f"Записей сейчас: {self.service.recording_count}")
        if running:
            started = getattr(self.service.runner, "_started_mono", 0.0)
            self._put(6, 3, f"Работает: {_format_uptime(time.monotonic() - started)}")
        if self.service.restart_pending:
            self._put(7, 3, f"Автоперезапуск через: {self.service.restart_in} сек")
        self._put(8, 3, "Канал и конфигурация", self._color(4) | curses.A_BOLD)
        channel = self.settings.owner_login or self.settings.owner_id or "не указан"
        bot = self.settings.bot_login or self.settings.bot_id or "не указан"
        self._put(9, 5, f"Канал: {channel}")
        self._put(10, 5, f"Аккаунт бота: {bot}")
        self._put(11, 5, f"Режим приложения: {'общий Client ID' if self.settings.app_mode == 'shared' else 'личный Client ID'}")
        self._put(13, 3, "Последние события", self._color(4) | curses.A_BOLD)
        recent = list(self.logs)[-max(1, height - 17):]
        for i, (level, message) in enumerate(recent):
            self._put(14 + i, 5, message, self._level_color(level))

    def _draw_logs(self, height: int, width: int) -> None:
        self._put(3, 3, f"Журнал событий — {len(self.logs)} строк (C — очистить)", self._color(4) | curses.A_BOLD)
        rows = list(self.logs)
        available = height - 6
        start = max(0, len(rows) - available - self.scroll)
        visible = rows[start:start + available]
        for i, (level, message) in enumerate(visible):
            self._put(4 + i, 3, message, self._level_color(level))

    def _draw_recordings(self, height: int, width: int) -> None:
        files = _recording_files(self.settings.recordings_dir)
        self._put(3, 3, f"Последние записи: {self.settings.recordings_dir}", self._color(4) | curses.A_BOLD)
        available = height - 6
        visible = files[self.scroll:self.scroll + available]
        if not files:
            self._put(5, 5, "Файлов записей пока нет.")
        for i, path in enumerate(visible):
            try:
                size = path.stat().st_size
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
                self._put(5 + i, 3, f"{stamp}  {size:>9,} Б  {path.name}")
            except OSError:
                continue

    def _draw_help(self) -> None:
        lines = [
            "УПРАВЛЕНИЕ",
            "",
            "S       Запустить или мягко остановить бота.",
            "R       Начать запись канала.",
            "T       Остановить запись канала.",
            "D       Просмотр последних файлов записей.",
            "L       Журнал событий; стрелки вверх/вниз — прокрутка.",
            "C       Очистить только отображаемый список лога.",
            "F1      Эта справка.",
            "Q       Корректно закрыть TUI и остановить запущенный бот.",
            "",
            "TUI использует тот же BotService и канал команд, что и GUI.",
            "Настройки читаются из .env. Для их изменения используйте GUI или .env.",
        ]
        for i, line in enumerate(lines):
            self._put(3 + i, 4, line, self._color(4) if i == 0 else 0)

    @staticmethod
    def _color(index: int) -> int:
        if curses.has_colors():
            return curses.color_pair(index)
        return curses.A_NORMAL

    @staticmethod
    def _level_color(level: int) -> int:
        if level >= logging.ERROR:
            return curses.color_pair(3) if curses.has_colors() else curses.A_NORMAL
        if level >= logging.WARNING:
            return curses.color_pair(2) if curses.has_colors() else curses.A_NORMAL
        return curses.A_NORMAL

    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        height, width = self.stdscr.getmaxyx()
        if y < 0 or y >= height or x >= width:
            return
        safe = str(text).replace("\x00", "")
        try:
            self.stdscr.addnstr(y, x, safe, max(0, width - x - 2), attr)
        except curses.error:
            pass


def _run_plain(service: BotService) -> int:
    """Fallback for terminals where curses is unavailable (notably stock Windows Python)."""
    settings = core.Settings.from_values(core.load_env_values())
    print(APP_TITLE)
    print("Команды: s — запуск/остановка, r — начать запись, t — остановить запись, l — показать лог, q — выход")
    try:
        while True:
            service.reap()
            try:
                level, message = core.log_queue.get_nowait()
                print(message)
            except Exception:
                pass
            command = input("> ").strip().lower()
            if command == "q":
                break
            if command == "s":
                if service.is_running:
                    service.stop()
                else:
                    settings = core.Settings.from_values(core.load_env_values())
                    missing = settings.missing()
                    if missing:
                        print("Не хватает настроек: " + ", ".join(missing))
                    else:
                        service.start(settings)
            elif command in ("r", "t") and service.is_running:
                core.send_control_command("start" if command == "r" else "stop")
            elif command == "l":
                while True:
                    try:
                        _, line = core.log_queue.get_nowait()
                        print(line)
                    except Exception:
                        break
    except (EOFError, KeyboardInterrupt):
        pass
    return 0


def main() -> int:
    mp.freeze_support()
    prepare_process()
    lock = InstanceLock()
    if not lock.acquire():
        print("Программа уже запущена из этой папки.", file=sys.stderr)
        return 3

    service = BotService()
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            print("TUI требует интерактивный терминал.", file=sys.stderr)
            return 2
        if curses is None:
            return _run_plain(service)
        try:
            curses.wrapper(lambda screen: TerminalApp(screen, service).run())
        except curses.error:
            return _run_plain(service)
        return 0
    finally:
        service.shutdown()
        lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
