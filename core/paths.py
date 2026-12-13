"""Пути программы и защита от отсутствия std-потоков в EXE/ELF без консоли."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

ENV_PATH = BASE_DIR / ".env"
DB_PATH = BASE_DIR / "tokens.db"
CONTROL_DIR = BASE_DIR / "control"


def ensure_std_streams() -> None:
    """В PyInstaller --windowed sys.stdout/stderr == None; любая запись в них
    роняет процесс. Подставляем «пустые» потоки, чтобы print/warnings не падали."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except OSError:
                pass


ensure_std_streams()