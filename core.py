"""Ядро Twitch-бота. Раньше был монолитом, теперь — фасад над модулями:

    paths         — пути программы + защита std-потоков
    config        — Settings, разбор/запись .env, константы
    helix         — Twitch Helix API (app-токен, ID по нику, эфир, значки)
    setup — лог-очередь, обработчики, файл с ротацией, IPC-счётчик
    control       — команды «start»/«stop» из окна через папку control/
    database      — SQLite-хранилище OAuth-токенов
    auth          — scope'ы и вывод ссылок OAuth в лог
    rec    — запись чата, !up / !rec, автостарт по эфиру
    bot           — класс Bot (AutoBot + EventSub)
    runner        — run_bot, _child_bot_entry, BotRunner

Импорт «from core import *» по-прежнему даёт всё, что нужно
bot_service.py и gui.py.

Можно запускать и без окна:  python core.py
"""

from __future__ import annotations

# Порядок важен: paths инициализирует std-потоки и BASE_DIR раньше всех.
from paths import *
from config import *
from helix import *
from setup import *
from setup import _gui_log, _sync_rec_count  # noqa: F401  (нужны снаружи)
from control import *
from database import *
from rec import *
from auth import *
from bot import *
from runner import *
from runner import _child_bot_entry  # noqa: F401  (BotRunner ссылается явно)


# ==========================================
# Запуск без окна:  python core.py
# ==========================================

if __name__ == "__main__":
    import asyncio
    import logging
    import multiprocessing as mp
    import sys

    mp.freeze_support()
    cli_settings = Settings.from_values(load_env_values())
    if cli_settings.missing():
        sys.exit("Заполните в .env: " + ", ".join(cli_settings.missing()))

    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    attach_log_handler(stream)
    cli_file_handler = make_file_handler(cli_settings)
    if cli_file_handler is not None:
        attach_log_handler(cli_file_handler)

    try:
        asyncio.run(run_bot(cli_settings))
    except KeyboardInterrupt:
        print("BOT DOWN")
    except ConfigError as exc:
        sys.exit(str(exc))
