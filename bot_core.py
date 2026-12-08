"""Ядро Twitch-бота: настройки из .env, сам бот и запуск в отдельном процессе.

Можно запускать и без окна:  python bot_core.py
"""

from __future__ import annotations

import os
import re
import sys
import time
import queue
import signal
import asyncio
import logging
import hashlib
import threading
import multiprocessing as mp
from dataclasses import dataclass, replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote

import aiohttp
import asqlite
import twitchio
from twitchio import eventsub
from twitchio.ext import commands

try:
    from dotenv import dotenv_values
except ImportError:  # python-dotenv не установлен - используем простой разбор
    dotenv_values = None


# ==========================================
# PATHS (всё относительно папки со скриптом)
# ==========================================

if getattr(sys, "frozen", False):  # если упакуете в бинарник через PyInstaller
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

ENV_PATH = BASE_DIR / ".env"
DB_PATH = BASE_DIR / "tokens.db"

# Разрешения, нужные только для чтения чата и ответов бота.
BOT_SCOPES = "user:read:chat user:write:chat user:bot"
OWNER_SCOPES = "channel:bot"

# Сколько секунд ждём мягкой остановки бота, прежде чем завершить процесс силой.
STOP_GRACE_SEC = 10.0
# Сколько опросов подряд канал должен быть «не в эфире», чтобы автозапись остановилась
# (защита от кратковременных сбоев/мерцания статуса на стороне Twitch).
OFFLINE_CONFIRM_POLLS = 2
# Пауза между ответами на !up в одном канале (защита от спама).
UP_COOLDOWN_SEC = 5

HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10)

LOGGER = logging.getLogger("ChatRecorder")


class ConfigError(RuntimeError):
    """Ошибка настроек (чего-то не хватает или значение неверное)."""


# ==========================================
# SETTINGS (.env)
# ==========================================

# Ключ -> значение по умолчанию. Порядок важен: так они пишутся в .env.
ENV_DEFAULTS = {
    "TWITCH_CLIENT_ID": "",
    "TWITCH_CLIENT_SECRET": "",
    "TWITCH_BOT_ID": "",
    "TWITCH_OWNER_ID": "",
    "TWITCH_BOT_LOGIN": "",
    "TWITCH_OWNER_LOGIN": "",
    "TWITCH_AUTO_SAVE_IDS": "true",
    "TWITCH_AUTO_RECORD": "false",
    "TWITCH_STREAM_POLL_SEC": "30",
    "TWITCH_MAX_LOG_AGE_DAYS": "0",
    "TWITCH_RECORDINGS_DIR": "chat_logs",
    "TWITCH_AUTH_BASE": "http://localhost:4343/oauth",
    "TWITCH_LOG_FILE": "bot.log",  # off / none / 0 - не писать лог в файл
}

_LOG_FILE_OFF = ("off", "none", "false", "0", "-")


def parse_bool(val: str, default: bool = False) -> bool:
    s = (val or "").strip().lower()
    if s in ("1", "true", "yes", "on", "y", "да"):
        return True
    if s in ("0", "false", "no", "off", "n", "нет"):
        return False
    return default


_parse_bool = parse_bool  # старое имя оставлено для совместимости


def _parse_int(val: str, default: int, min_val: int = 0) -> int:
    try:
        parsed = int((val or "").strip())
        return max(min_val, parsed)
    except (ValueError, TypeError):
        return default


def normalize_login(value: str) -> str:
    return (value or "").strip().lstrip("@").lower()


# --- разбор .env без python-dotenv ---

_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "a": "\a", "b": "\b",
            "f": "\f", "v": "\v", "\\": "\\", '"': '"', "'": "'"}
_ESCAPE_RE = re.compile(r"\\([nrtabfv\\\"'])")
_QUOTED_RE = re.compile(r'^(["\'])((?:\\.|(?!\1).)*)\1\s*(?:#.*)?$')


def _unescape(text: str) -> str:
    # Один проход: так \\" и \\n раскрываются правильно (как в python-dotenv).
    return _ESCAPE_RE.sub(lambda m: _ESCAPES[m.group(1)], text)


def _parse_env_fallback(path: Path) -> dict:
    """Минимальный разбор .env на случай, если python-dotenv не установлен."""
    values = {}
    # utf-8-sig: Блокнот Windows любит добавлять BOM, который иначе портит первый ключ.
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, val = line.partition("=")
        val = val.strip()
        match = _QUOTED_RE.match(val)
        if match:
            val = match.group(2)
            if match.group(1) == '"':
                val = _unescape(val)
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        values[key.strip()] = val
    return values


def load_env_values(include_environ: bool = True) -> dict:
    """Читает .env (если есть); затем переменные окружения; затем умолчания."""
    file_values = {}
    if ENV_PATH.exists():
        try:
            if dotenv_values is not None:
                file_values = dict(
                    dotenv_values(ENV_PATH, encoding="utf-8-sig", interpolate=False)
                )
            else:
                file_values = _parse_env_fallback(ENV_PATH)
        except Exception:
            LOGGER.exception("Не удалось прочитать %s", ENV_PATH)

    result = {}
    for key, default in ENV_DEFAULTS.items():
        value = file_values.get(key) or (os.environ.get(key) if include_environ else None) or default
        result[key] = value.strip()
    return result


def _quote(value: str) -> str:
    value = value.replace("\r", "").strip()
    if any(c in value for c in " #'\"\\$\n"):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return value


def _atomic_write_private(path: Path, text: str) -> None:
    """Пишет файл через временный и os.replace; на Linux/macOS права 0600 с самого начала."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def save_env_values(values: dict) -> None:
    """Записывает значения в .env (атомарно, чтобы не потерять файл при сбое)."""
    lines = ["# Настройки Twitch-бота. Не публикуйте этот файл!"]
    for key in ENV_DEFAULTS:
        raw = values.get(key)
        lines.append(f"{key}={_quote(str(raw if raw is not None else '').strip())}")
    _atomic_write_private(ENV_PATH, "\n".join(lines) + "\n")


def _resolve_path(text: str) -> Path:
    path = Path(text).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    bot_id: str
    owner_id: str
    bot_login: str
    owner_login: str
    auto_save_ids: bool
    auto_record: bool
    stream_poll_sec: int
    max_log_age_days: int
    recordings_dir: Path
    auth_base: str
    log_file: Path | None = None

    @classmethod
    def from_values(cls, values: dict) -> "Settings":
        def get(key):
            return str(values.get(key) or ENV_DEFAULTS[key]).strip()

        raw_log = get("TWITCH_LOG_FILE")
        log_file = None if raw_log.lower() in _LOG_FILE_OFF else _resolve_path(raw_log)

        return cls(
            client_id=get("TWITCH_CLIENT_ID"),
            client_secret=get("TWITCH_CLIENT_SECRET"),
            bot_id=get("TWITCH_BOT_ID"),
            owner_id=get("TWITCH_OWNER_ID"),
            bot_login=normalize_login(get("TWITCH_BOT_LOGIN")),
            owner_login=normalize_login(get("TWITCH_OWNER_LOGIN")),
            auto_save_ids=parse_bool(get("TWITCH_AUTO_SAVE_IDS"), default=True),
            auto_record=parse_bool(get("TWITCH_AUTO_RECORD"), default=False),
            stream_poll_sec=_parse_int(get("TWITCH_STREAM_POLL_SEC"), default=30, min_val=10),
            max_log_age_days=_parse_int(get("TWITCH_MAX_LOG_AGE_DAYS"), default=0, min_val=0),
            recordings_dir=_resolve_path(get("TWITCH_RECORDINGS_DIR")),
            auth_base=get("TWITCH_AUTH_BASE").rstrip("/"),
            log_file=log_file,
        )

    def missing(self) -> list:
        """Какие обязательные поля не заполнены (с учётом автопоиска ID по логину)."""
        missing_fields = []
        if not self.client_id:
            missing_fields.append("TWITCH_CLIENT_ID")
        if not self.client_secret:
            # twitchio 3 отказывается стартовать без секрета (Bot.login -> RuntimeError)
            missing_fields.append("TWITCH_CLIENT_SECRET")

        can_resolve = bool(self.client_id and self.client_secret)
        if not self.bot_id and not (can_resolve and self.bot_login):
            missing_fields.append("TWITCH_BOT_ID (или TWITCH_BOT_LOGIN + CLIENT_SECRET)")
        if not self.owner_id and not (can_resolve and self.owner_login):
            missing_fields.append("TWITCH_OWNER_ID (или TWITCH_OWNER_LOGIN + CLIENT_SECRET)")

        return missing_fields


# ==========================================
# TWITCH HELIX (ID по нику и статус эфира)
# ==========================================

class HelixError(Exception):
    """Ошибка обращения к Twitch API (сеть, токен, HTTP-статус)."""


class HelixClient:
    """Минимальный клиент Helix: одна HTTP-сессия и кэш app-токена до его истечения."""

    TOKEN_URL = "https://id.twitch.tv/oauth2/token"
    API_URL = "https://api.twitch.tv/helix"

    def __init__(self, client_id: str, client_secret: str):
        self.client_id = client_id
        self.client_secret = client_secret
        self._session: aiohttp.ClientSession | None = None
        self._token: str | None = None
        self._expires_at = 0.0
        self._token_lock = asyncio.Lock()

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    async def _ensure_token(self, force: bool = False) -> str:
        if not self.client_id or not self.client_secret:
            raise HelixError("не заданы CLIENT_ID / CLIENT_SECRET")
        async with self._token_lock:
            if not force and self._token and time.monotonic() < self._expires_at:
                return self._token
            self._token = None
            try:
                # Секрет уходит в теле запроса, а не в URL (так он не попадёт в логи прокси).
                async with self._get_session().post(
                    self.TOKEN_URL,
                    data={
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                        "grant_type": "client_credentials",
                    },
                ) as resp:
                    if resp.status != 200:
                        body = (await resp.text())[:200]
                        raise HelixError(f"app token: HTTP {resp.status} {body}")
                    data = await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise HelixError(f"app token: {exc}") from exc

            token = data.get("access_token")
            if not token:
                raise HelixError("app token: в ответе нет access_token")
            expires_in = float(data.get("expires_in") or 3600)
            self._token = token
            self._expires_at = time.monotonic() + max(60.0, expires_in - 300.0)
            return token

    async def _get(self, path: str, params: list[tuple[str, str]]) -> dict:
        for attempt in (1, 2):
            token = await self._ensure_token(force=attempt == 2)
            headers = {"Client-Id": self.client_id, "Authorization": f"Bearer {token}"}
            try:
                async with self._get_session().get(
                    f"{self.API_URL}{path}", headers=headers, params=params
                ) as resp:
                    if resp.status == 401 and attempt == 1:
                        continue  # токен мог протухнуть - получим новый и повторим
                    if resp.status != 200:
                        raise HelixError(f"{path}: HTTP {resp.status}")
                    return await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise HelixError(f"{path}: {exc}") from exc
        raise HelixError(f"{path}: токен отклонён (HTTP 401)")

    async def resolve_logins(self, logins: list[str]) -> dict[str, str]:
        """Возвращает {login_lower: user_id}. Несуществующие логины в результат не попадают."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in logins:
            name = normalize_login(item)
            if name and not name.isdigit() and name not in seen:
                seen.add(name)
                cleaned.append(name)

        result: dict[str, str] = {}
        for i in range(0, len(cleaned), 100):  # Helix /users: до 100 логинов за запрос
            batch = cleaned[i : i + 100]
            payload = await self._get("/users", [("login", n) for n in batch])
            for user in payload.get("data", []):
                u_login = (user.get("login") or "").lower()
                u_id = str(user.get("id") or "")
                if u_login and u_id:
                    result[u_login] = u_id
        return result

    async def live_user_ids(self, user_ids: list[str]) -> set[str]:
        """Множество user_id, которые сейчас в эфире. При сбое бросает HelixError
        (чтобы «не удалось узнать» не путали с «не в эфире»)."""
        ids = [str(u).strip() for u in user_ids if str(u).strip()]
        live: set[str] = set()
        for i in range(0, len(ids), 100):
            batch = ids[i : i + 100]
            payload = await self._get("/streams", [("user_id", u) for u in batch])
            for stream in payload.get("data", []):
                uid = str(stream.get("user_id") or "")
                if uid and stream.get("type", "live") == "live":
                    live.add(uid)
        return live


async def resolve_logins_to_ids(client_id: str, client_secret: str, logins: list[str]) -> dict[str, str]:
    """Обёртка для разового запроса. Бросает HelixError при сбое."""
    helix = HelixClient(client_id, client_secret)
    try:
        return await helix.resolve_logins(logins)
    finally:
        await helix.close()


async def ensure_resolved_settings(settings: Settings) -> Settings:
    """Подтягивает недостающие bot_id / owner_id по никам и при необходимости сохраняет в .env."""
    bot_id = settings.bot_id.strip()
    owner_id = settings.owner_id.strip()
    bot_login = normalize_login(settings.bot_login)
    owner_login = normalize_login(settings.owner_login)

    # Если в поле ID случайно вписали логин (не цифры), переносим его в логин
    if bot_id and not bot_id.isdigit():
        bot_login = bot_login or normalize_login(bot_id)
        bot_id = ""
    if owner_id and not owner_id.isdigit():
        owner_login = owner_login or normalize_login(owner_id)
        owner_id = ""

    to_resolve = []
    if not bot_id and bot_login:
        to_resolve.append(bot_login)
    if not owner_id and owner_login:
        to_resolve.append(owner_login)

    resolved: dict[str, str] = {}
    if to_resolve and settings.client_id and settings.client_secret:
        try:
            resolved = await resolve_logins_to_ids(
                settings.client_id, settings.client_secret, to_resolve
            )
        except HelixError as exc:
            LOGGER.error("Не удалось определить ID по логину: %s", exc)

    updated = False
    if not bot_id and bot_login:
        if bot_login in resolved:
            bot_id = resolved[bot_login]
            updated = True
            LOGGER.info("Автоопределён TWITCH_BOT_ID для '%s': %s", bot_login, bot_id)
        elif resolved:
            LOGGER.error("Пользователь '%s' (бот) не найден на Twitch.", bot_login)
    if not owner_id and owner_login:
        if owner_login in resolved:
            owner_id = resolved[owner_login]
            updated = True
            LOGGER.info("Автоопределён TWITCH_OWNER_ID для '%s': %s", owner_login, owner_id)
        elif resolved:
            LOGGER.error("Пользователь '%s' (владелец) не найден на Twitch.", owner_login)

    if updated and settings.auto_save_ids:
        try:
            # Берём только содержимое .env (без переменных окружения), чтобы не
            # переписывать секреты из окружения в файл.
            env_vals = load_env_values(include_environ=False)
            env_vals["TWITCH_BOT_ID"] = bot_id
            env_vals["TWITCH_OWNER_ID"] = owner_id
            env_vals["TWITCH_BOT_LOGIN"] = bot_login
            env_vals["TWITCH_OWNER_LOGIN"] = owner_login
            save_env_values(env_vals)
            LOGGER.info("Обновлённые ID записаны в %s", ENV_PATH)
        except OSError as exc:
            LOGGER.warning("Не удалось сохранить ID в .env: %s", exc)

    return replace(
        settings,
        bot_id=bot_id,
        owner_id=owner_id,
        bot_login=bot_login,
        owner_login=owner_login,
    )


# ==========================================
# LOGGING -> queue (для окна)
# ==========================================

log_queue: "queue.Queue[tuple[int, str]]" = queue.Queue()
_ipc_log_queue = None
_ipc_rec_count = None

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_gui_formatter = logging.Formatter(_LOG_FORMAT, "%H:%M:%S")


class QueueLogHandler(logging.Handler):
    """Кладёт строки логов в очередь - её безопасно читать из GUI-потока."""

    def __init__(self, q):
        super().__init__(level=logging.INFO)
        self.q = q
        self.setFormatter(_gui_formatter)

    def emit(self, record):
        try:
            self.q.put_nowait((record.levelno, self.format(record)))
        except Exception:
            self.handleError(record)


def _gui_log(level: int, message: str) -> None:
    """Кладёт сообщение прямо в очередь окна (из процесса GUI)."""
    record = LOGGER.makeRecord(LOGGER.name, level, __file__, 0, message, (), None)
    try:
        log_queue.put_nowait((level, _gui_formatter.format(record)))
    except Exception:
        pass


_LOGGER_NAMES = ("ChatRecorder", "twitchio")


def attach_log_handler(handler: logging.Handler) -> None:
    for name in _LOGGER_NAMES:
        logger = logging.getLogger(name)
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)


def detach_log_handler(handler: logging.Handler) -> None:
    for name in _LOGGER_NAMES:
        logging.getLogger(name).removeHandler(handler)


def make_file_handler(settings: Settings) -> logging.Handler | None:
    """Файловый лог с ротацией (хэши записей остаются в истории и после закрытия окна)."""
    if settings.log_file is None:
        return None
    try:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            settings.log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    except OSError as exc:
        LOGGER.warning("Не удалось открыть файл лога %s: %s", settings.log_file, exc)
        return None
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT, "%Y-%m-%d %H:%M:%S"))
    return handler


def _sync_rec_count(count: int) -> None:
    if _ipc_rec_count is not None:
        try:
            with _ipc_rec_count.get_lock():
                _ipc_rec_count.value = int(count)
        except Exception:
            pass


# ==========================================
# MAIN BOT
# ==========================================

class Bot(commands.AutoBot):

    def __init__(self, token_database, subscriptions, settings: Settings):
        self.token_database = token_database
        self.settings = settings
        self.recorder = None
        self.start_time = time.monotonic()

        super().__init__(
            client_id=settings.client_id,
            client_secret=settings.client_secret,
            bot_id=settings.bot_id,
            owner_id=settings.owner_id,
            prefix="!",
            subscriptions=subscriptions,
            force_subscribe=True,
        )

    async def setup_hook(self):
        self.recorder = RecorderCommands(self)
        await self.add_component(self.recorder)
        if self.settings.auto_record:
            await self.recorder.start_auto_record_loop()

    async def event_oauth_authorized(self, payload):
        await self.add_token(payload.access_token, payload.refresh_token)

        # Без user_id подписываться некуда; на канале самого бота подписка не нужна.
        if not payload.user_id or payload.user_id == self.bot_id:
            return

        subscriptions = [
            eventsub.ChatMessageSubscription(
                broadcaster_user_id=payload.user_id,
                user_id=self.bot_id,
            )
        ]

        result = await self.multi_subscribe(subscriptions)

        if result.errors:
            LOGGER.error("EventSub errors: %s", result.errors)

    async def add_token(self, token, refresh):
        result = await super().add_token(token, refresh)

        user_id = getattr(result, "user_id", None)
        if not user_id:
            return result

        async with self.token_database.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO tokens (user_id, token, refresh)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    token = excluded.token,
                    refresh = excluded.refresh
                """,
                (str(user_id), token, refresh),
            )

        return result

    async def event_ready(self):
        LOGGER.info("Бот авторизован: %s", self.bot_id)


# ==========================================
# COMMANDS
# ==========================================

def file_hashes(path):
    """Считает SHA256 и MD5 файла (вызывается в отдельном потоке)."""
    sha256 = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)  # MD5 тут только как контрольная сумма

    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            sha256.update(block)
            md5.update(block)

    return sha256.hexdigest(), md5.hexdigest()


# Имя файла записи: <канал>_<ГГГГ-ММ-ДД>_<ЧЧ-ММ-СС>[_N].txt
_LOG_NAME_RE = re.compile(r".+_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:_\d+)?\.txt$")


class RecorderCommands(commands.Component):

    def __init__(self, bot):
        self.bot = bot
        # Активные записи: broadcaster_id -> (файл, путь к файлу, канал/имя)
        self.recordings = {}
        self._lock = asyncio.Lock()
        self._poll_task: asyncio.Task | None = None
        self._was_live = False
        self._offline_polls = 0
        self._auto_started_ids: set[str] = set()
        self._up_last: dict[str, float] = {}
        _sync_rec_count(0)

    # --------------------------------------
    # AUTO RECORD (по статусу эфира)
    # --------------------------------------

    async def start_auto_record_loop(self):
        """Запускает фоновую проверку статуса стрима при включённом TWITCH_AUTO_RECORD."""
        settings = self.bot.settings
        if not (settings.client_id and settings.client_secret):
            LOGGER.warning("Автозапись отключена: для опроса эфира нужен TWITCH_CLIENT_SECRET.")
            return
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(self._stream_poll_loop())
            LOGGER.info("Автозапись по эфиру включена (интервал %s сек).", settings.stream_poll_sec)

    async def _stream_poll_loop(self):
        settings = self.bot.settings
        owner_id = str(settings.owner_id).strip()
        if not owner_id:
            return

        helix = HelixClient(settings.client_id, settings.client_secret)
        last_error: str | None = None
        try:
            while True:
                try:
                    live_ids = await helix.live_user_ids([owner_id])
                    if last_error is not None:
                        LOGGER.info("Автозапись: связь с Twitch API восстановлена.")
                        last_error = None
                    await self._handle_live_state(owner_id, owner_id in live_ids)
                except Exception as exc:
                    # Пишем только при смене ошибки, чтобы не засорять лог каждые N секунд.
                    message = f"{type(exc).__name__}: {exc}"
                    if message != last_error:
                        LOGGER.warning("Автозапись: не удалось проверить статус эфира (%s)", message)
                        last_error = message

                await asyncio.sleep(settings.stream_poll_sec)
        finally:
            await helix.close()

    async def _handle_live_state(self, owner_id: str, is_live: bool):
        stopped_path: Path | None = None

        async with self._lock:
            if is_live:
                self._offline_polls = 0
                if not self._was_live and owner_id not in self.recordings:
                    channel_name = self.bot.settings.owner_login or owner_id
                    try:
                        self._open_recording_locked(owner_id, channel_name)
                    except OSError:
                        LOGGER.exception("Автостарт записи не удался (повторю при следующем опросе)")
                        return
                    self._auto_started_ids.add(owner_id)
                    LOGGER.info("Автостарт записи: канал %s ушёл в эфир.", channel_name)
                self._was_live = True
            elif self._was_live:
                self._offline_polls += 1
                if self._offline_polls >= OFFLINE_CONFIRM_POLLS:
                    self._was_live = False
                    self._offline_polls = 0
                    if owner_id in self._auto_started_ids:
                        self._auto_started_ids.discard(owner_id)
                        if owner_id in self.recordings:
                            _, stopped_path, _ = self._close_recording_locked(owner_id)

        # Хэши считаем вне блокировки: чтение большого файла не должно тормозить команды.
        if stopped_path is not None:
            await self._finalize_file(stopped_path, "Автостоп записи (эфир завершён)")

    # --------------------------------------
    # CHAT RECORDING (listener)
    # --------------------------------------

    @commands.Component.listener()
    async def event_message(self, payload: twitchio.ChatMessage):
        rec = self.recordings.get(str(payload.broadcaster.id))
        if rec is None:
            return

        try:
            timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
            text = str(payload.text).replace("\r", " ").replace("\n", " ")
            file = rec[0]
            file.write(f"[{timestamp}] {payload.chatter.name}: {text}\n")
            file.flush()
        except Exception:
            LOGGER.exception("Не удалось записать сообщение в файл записи")

    def _cleanup_old_logs(self, recordings_dir: Path):
        """Удаляет старые логи чата, если задан TWITCH_MAX_LOG_AGE_DAYS > 0.
        Трогает только файлы с нашим шаблоном имени и не трогает активные записи."""
        max_days = self.bot.settings.max_log_age_days
        if max_days <= 0 or not recordings_dir.exists():
            return
        cutoff = time.time() - max_days * 86400
        active = {rec[1] for rec in self.recordings.values()}
        for item in recordings_dir.glob("*.txt"):
            try:
                if (
                    item not in active
                    and _LOG_NAME_RE.match(item.name)
                    and item.is_file()
                    and item.stat().st_mtime < cutoff
                ):
                    item.unlink()
                    LOGGER.info("Удалён старый лог чата: %s", item.name)
            except Exception:
                LOGGER.debug("Не удалось удалить старый лог %s", item, exc_info=True)

    def _open_recording_locked(self, broadcaster_id: str, channel_name: str) -> Path:
        recordings_dir = self.bot.settings.recordings_dir
        recordings_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_old_logs(recordings_dir)

        safe_channel = "".join(
            c if c.isalnum() or c in ("-", "_") else "_" for c in channel_name
        ) or broadcaster_id
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")

        # Режим "x": существующий файл никогда не перезаписывается
        # (две записи за одну секунду получат суффикс _1, _2, ...).
        file = path = None
        for n in range(100):
            suffix = "" if n == 0 else f"_{n}"
            path = recordings_dir / f"{safe_channel}_{stamp}{suffix}.txt"
            try:
                file = open(path, "x", encoding="utf-8")
                break
            except FileExistsError:
                continue
        if file is None:
            raise OSError(f"Не удалось подобрать свободное имя файла для {safe_channel}_{stamp}")

        self.recordings[broadcaster_id] = (file, path, safe_channel)
        _sync_rec_count(len(self.recordings))
        LOGGER.info("Запись начата: %s", path)
        return path

    def _close_recording_locked(self, broadcaster_id: str):
        file, path, channel_name = self.recordings.pop(broadcaster_id)
        _sync_rec_count(len(self.recordings))
        try:
            file.close()
        except Exception:
            pass
        return file, path, channel_name

    async def _finalize_file(self, path: Path, title: str):
        """Считает хэши закрытого файла и пишет их в лог. Возвращает (sha256, md5) или None."""
        try:
            sha256_hex, md5_hex = await asyncio.to_thread(file_hashes, path)
        except Exception:
            LOGGER.exception("Не удалось посчитать хэши файла %s", path)
            return None
        LOGGER.info("%s: %s | SHA256: %s | MD5: %s", title, path, sha256_hex, md5_hex)
        return sha256_hex, md5_hex

    def close_all(self):
        """Закрывает все открытые файлы записей (и логирует их хэши)."""
        for item in list(self.recordings.values()):
            file, path = item[0], item[1]
            try:
                file.close()
            except Exception:
                pass
            try:
                sha256_hex, md5_hex = file_hashes(path)
                LOGGER.info(
                    "Запись закрыта при остановке: %s | SHA256: %s | MD5: %s",
                    path, sha256_hex, md5_hex,
                )
            except Exception:
                LOGGER.exception("Не удалось посчитать хэши файла %s", path)
        self.recordings.clear()
        self._auto_started_ids.clear()
        _sync_rec_count(0)

    async def component_teardown(self):
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        self.close_all()

    # --------------------------------------
    # HELPERS
    # --------------------------------------

    async def can_record(self, ctx):
        chatter_id = str(ctx.chatter.id)
        return (
            chatter_id == str(self.bot.settings.owner_id)
            or chatter_id == str(ctx.broadcaster.id)
            or bool(ctx.chatter.moderator)
        )

    # --------------------------------------
    # !up
    # --------------------------------------

    @commands.command(name="up")
    async def up(self, ctx: commands.Context):
        broadcaster_id = str(ctx.broadcaster.id)
        now = time.monotonic()
        if now - self._up_last.get(broadcaster_id, -1e9) < UP_COOLDOWN_SEC:
            return
        self._up_last[broadcaster_id] = now

        uptime = int(now - self.bot.start_time)

        hours, remainder = divmod(uptime, 3600)
        minutes, seconds = divmod(remainder, 60)

        text = f"BOT UP {hours}H {minutes}M {seconds}S"

        if broadcaster_id in self.recordings:
            text += " | REC ON"

        await ctx.reply(text)

    # --------------------------------------
    # !rec (старт / стоп)
    # --------------------------------------

    @commands.command(name="rec")
    async def rec(self, ctx: commands.Context):
        if not await self.can_record(ctx):
            await ctx.reply(
                "Команда доступна только владельцу канала и модераторам."
            )
            return

        broadcaster_id = str(ctx.broadcaster.id)

        # Под блокировкой только быстрые операции с файлом; хэши и ответ в чат - снаружи.
        async with self._lock:
            if broadcaster_id in self.recordings:
                self._auto_started_ids.discard(broadcaster_id)
                _, path, _ = self._close_recording_locked(broadcaster_id)
                started = False
            else:
                channel_name = getattr(ctx.broadcaster, "name", None) or broadcaster_id
                try:
                    path = self._open_recording_locked(broadcaster_id, channel_name)
                except OSError as exc:
                    LOGGER.exception("Не удалось начать запись")
                    path = None
                    error = exc
                started = True

        if started:
            if path is None:
                await ctx.reply(f"Не удалось начать запись: {error}")
            else:
                await ctx.reply(f"REC ON: {path.name}")
            return

        hashes = await self._finalize_file(path, "Запись остановлена")
        if hashes is None:
            await ctx.reply("REC OFF. Файл сохранён, но хэши посчитать не удалось.")
            return

        sha256_hex, md5_hex = hashes
        await ctx.reply(
            f"REC OFF: {path.name} | "
            f"SHA256: {sha256_hex} | MD5: {md5_hex}"
        )


# ==========================================
# DATABASE
# ==========================================

async def setup_database(pool, settings: Settings):
    async with pool.acquire() as connection:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tokens (
                user_id TEXT PRIMARY KEY,
                token TEXT NOT NULL,
                refresh TEXT NOT NULL
            )
            """
        )

        cursor = await connection.execute(
            "SELECT user_id, token, refresh FROM tokens"
        )
        rows = await cursor.fetchall()

    try:
        os.chmod(DB_PATH, 0o600)  # в базе лежат токены доступа
    except OSError:
        pass

    tokens = []
    subscriptions = []

    for row in rows:
        user_id = str(row["user_id"])
        tokens.append((user_id, row["token"], row["refresh"]))
        if user_id != settings.bot_id:
            subscriptions.append(
                eventsub.ChatMessageSubscription(
                    broadcaster_user_id=user_id,
                    user_id=settings.bot_id,
                )
            )

    return tokens, subscriptions


def report_auth_status(settings: Settings, accepted_ids: set[str]) -> None:
    """Проверяет, есть ли рабочие токены бота и владельца, и печатает
    ссылки для авторизации, если чего-то не хватает."""
    problems = False

    if settings.bot_id not in accepted_ids:
        problems = True
        LOGGER.warning(
            "НЕТ рабочего токена БОТА. Откройте в браузере (залогиньтесь аккаунтом бота): "
            "%s?scopes=%s&force_verify=true",
            settings.auth_base, quote(BOT_SCOPES, safe=":"),
        )

    if settings.owner_id not in accepted_ids:
        problems = True
        LOGGER.warning(
            "НЕТ рабочего токена ВЛАДЕЛЬЦА. Откройте в браузере (залогиньтесь аккаунтом "
            "владельца канала): %s?scopes=%s&force_verify=true",
            settings.auth_base, quote(OWNER_SCOPES, safe=":"),
        )

    if problems:
        LOGGER.info(
            "Если Twitch ругается на redirect_uri, добавьте в консоли разработчика в "
            "OAuth Redirect URLs адрес %s/callback", settings.auth_base,
        )

    if not settings.client_secret:
        problems = True
        LOGGER.warning(
            "CLIENT_SECRET пустой: токены не смогут обновляться автоматически "
            "и будут умирать примерно через 4 часа, а автозапись и поиск ID по нику работать не будут."
        )

    if not problems:
        LOGGER.info("Токены бота и владельца найдены.")


# ==========================================
# RUN (корутина бота)
# ==========================================

async def run_bot(settings: Settings, on_bot=None):
    """Основная корутина. Завершается при отмене задачи (cancel)."""
    settings = await ensure_resolved_settings(settings)

    problems = list(settings.missing())
    if not settings.bot_id:
        problems.append("TWITCH_BOT_ID (не удалось определить по логину)")
    if not settings.owner_id:
        problems.append("TWITCH_OWNER_ID (не удалось определить по логину)")
    if problems:
        raise ConfigError("Не хватает настроек в .env: " + ", ".join(problems))

    async with asqlite.create_pool(str(DB_PATH)) as pool:
        tokens, subscriptions = await setup_database(pool, settings)

        async with Bot(
            token_database=pool,
            subscriptions=subscriptions,
            settings=settings,
        ) as bot:
            if on_bot is not None:
                on_bot(bot)
            try:
                accepted: set[str] = set()
                for user_id, token, refresh in tokens:
                    try:
                        await bot.add_token(token, refresh)
                        accepted.add(user_id)
                    except Exception as exc:
                        # Один «мёртвый» токен не должен валить запуск всего бота.
                        LOGGER.error(
                            "Токен пользователя %s не принят Twitch (%s: %s). "
                            "Нужна повторная авторизация.",
                            user_id, type(exc).__name__, exc,
                        )
                report_auth_status(settings, accepted)

                await bot.start(load_tokens=False)
            finally:
                # Гарантированно закрываем файлы записей при любой остановке.
                if bot.recorder is not None:
                    bot.recorder.close_all()


# ==========================================
# CHILD PROCESS ENTRYPOINT
# ==========================================

def _child_bot_entry(settings: Settings, ipc_log_queue, ipc_rec_count, stop_event=None) -> None:
    """Точка входа в дочернем процессе: здесь свой main thread и свой event loop."""
    global _ipc_log_queue, _ipc_rec_count
    _ipc_log_queue = ipc_log_queue
    _ipc_rec_count = ipc_rec_count
    _sync_rec_count(0)

    handlers: list[logging.Handler] = [QueueLogHandler(ipc_log_queue)]
    file_handler = make_file_handler(settings)
    if file_handler is not None:
        handlers.append(file_handler)
    for handler in handlers:
        attach_log_handler(handler)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main_task = loop.create_task(run_bot(settings))
    exit_code = 0

    def _request_stop(*_args):
        try:
            if not main_task.done():
                loop.call_soon_threadsafe(main_task.cancel)
        except RuntimeError:  # цикл уже закрыт
            pass

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _request_stop)
        except Exception:
            pass

    # На Windows Process.terminate() убивает процесс жёстко и обработчики сигналов
    # не вызываются, поэтому мягкая остановка идёт через multiprocessing.Event.
    if stop_event is not None:
        def _watch_stop_event():
            stop_event.wait()
            _request_stop()

        threading.Thread(target=_watch_stop_event, name="StopWatcher", daemon=True).start()

    try:
        loop.run_until_complete(main_task)
    except asyncio.CancelledError:
        pass
    except ConfigError as exc:
        LOGGER.error("%s", exc)
        exit_code = 2
    except Exception:
        LOGGER.exception("Бот завершился с ошибкой")
        exit_code = 1
    finally:
        try:
            pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            loop.run_until_complete(loop.shutdown_asyncgens())
            if hasattr(loop, "shutdown_default_executor"):
                loop.run_until_complete(loop.shutdown_default_executor())
        except Exception:
            pass
        loop.close()
        _sync_rec_count(0)
        for handler in handlers:
            detach_log_handler(handler)
        if file_handler is not None:
            file_handler.close()

    if exit_code:
        sys.exit(exit_code)


# ==========================================
# RUNNER (бот в отдельном процессе + мост логов в GUI)
# ==========================================

class BotRunner:
    """Запускает бота в отдельном процессе и перекидывает логи в log_queue."""

    def __init__(self):
        self._ctx = mp.get_context("spawn")
        self._proc: mp.Process | None = None
        self._ipc_log_queue = None
        self._ipc_rec_count = None
        self._stop_event = None
        self._pump_stop: threading.Event | None = None
        self._pump_thread: threading.Thread | None = None
        self._stopping = False
        self._forced = False

    # ---- состояние (безопасно читать из GUI-потока) ----

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    @property
    def state(self) -> str:
        if not self.is_running:
            return "stopped"
        return "stopping" if self._stopping else "running"

    @property
    def recording_count(self) -> int:
        if not self.is_running or self._ipc_rec_count is None:
            return 0
        try:
            return int(self._ipc_rec_count.value)
        except Exception:
            return 0

    # ---- управление ----

    def start(self, settings: Settings) -> bool:
        if self.is_running:
            return False

        self._cleanup_finished()
        self._stopping = False
        self._forced = False

        ipc_log_queue = self._ctx.Queue()
        ipc_rec_count = self._ctx.Value("i", 0)
        stop_event = self._ctx.Event()

        # daemon=True: если окно закрыли аварийно, дочерний процесс не останется «сиротой».
        proc = self._ctx.Process(
            target=_child_bot_entry,
            args=(settings, ipc_log_queue, ipc_rec_count, stop_event),
            name="TwitchBotProcess",
            daemon=True,
        )

        _gui_log(logging.INFO, "Запуск бота...")
        try:
            proc.start()
        except Exception as exc:
            _gui_log(logging.ERROR, f"Не удалось запустить процесс бота: {exc}")
            return False

        self._proc = proc
        self._ipc_log_queue = ipc_log_queue
        self._ipc_rec_count = ipc_rec_count
        self._stop_event = stop_event
        self._pump_stop = threading.Event()
        self._pump_thread = threading.Thread(
            target=self._pump_logs,
            args=(ipc_log_queue, self._pump_stop),
            name="BotLogPumpThread",
            daemon=True,
        )
        self._pump_thread.start()
        return True

    def stop(self) -> None:
        """Мягкая остановка; если бот не успел за STOP_GRACE_SEC - принудительно."""
        proc = self._proc
        if proc is None or not proc.is_alive() or self._stopping:
            return
        self._stopping = True
        _gui_log(logging.INFO, "Остановка бота...")
        try:
            self._stop_event.set()
        except Exception:
            pass
        threading.Thread(
            target=self._watchdog, args=(proc,), name="BotStopWatchdog", daemon=True
        ).start()

    def force_stop(self) -> None:
        """Немедленно завершает процесс бота (файлы записей могут не закрыться штатно)."""
        proc = self._proc
        if proc is None or not proc.is_alive():
            return
        self._forced = True
        self._stopping = True
        try:
            proc.terminate()
        except Exception:
            pass

    def join(self, timeout=None) -> None:
        if self._proc is not None:
            self._proc.join(timeout)
        self._cleanup_finished()

    def reap(self) -> None:
        """Вызывайте периодически из GUI: подчищает завершившийся процесс и пишет итог в лог."""
        self._cleanup_finished()

    # ---- внутреннее ----

    def _watchdog(self, proc) -> None:
        deadline = time.monotonic() + STOP_GRACE_SEC
        while time.monotonic() < deadline:
            if not proc.is_alive():
                return
            time.sleep(0.2)
        _gui_log(
            logging.WARNING,
            f"Бот не остановился за {STOP_GRACE_SEC:.0f} сек - завершаю принудительно.",
        )
        self.force_stop()
        time.sleep(3.0)
        if proc.is_alive():
            try:
                proc.kill()
            except Exception:
                pass

    @staticmethod
    def _pump_logs(src, stop: threading.Event) -> None:
        def drain():
            while True:
                try:
                    log_queue.put_nowait(src.get_nowait())
                except queue.Empty:
                    return
                except Exception:
                    return

        while not stop.is_set():
            try:
                item = src.get(timeout=0.2)
            except queue.Empty:
                continue
            except (EOFError, OSError, ValueError):  # очередь закрыта
                break
            except Exception:  # например, не удалось распаковать сообщение - не умираем
                time.sleep(0.2)
                continue
            log_queue.put_nowait(item)
        drain()

    def _cleanup_finished(self) -> None:
        proc = self._proc
        if proc is None or proc.is_alive():
            return
        try:
            proc.join(timeout=1.0)
        except Exception:
            pass

        if self._pump_stop is not None:
            self._pump_stop.set()
        if self._pump_thread is not None:
            self._pump_thread.join(timeout=2.0)

        code = proc.exitcode
        if self._forced:
            _gui_log(logging.WARNING, "Бот остановлен принудительно.")
        elif self._stopping or code == 0:
            _gui_log(logging.INFO, "Бот остановлен.")
        else:
            _gui_log(logging.ERROR, f"Процесс бота завершился сам (код {code}). Подробности выше в логе.")

        self._proc = None
        self._stopping = False
        self._forced = False
        self._pump_stop = None
        self._pump_thread = None
        self._ipc_log_queue = None
        self._ipc_rec_count = None
        self._stop_event = None


# ==========================================
# Запуск без окна:  python bot_core.py
# ==========================================

if __name__ == "__main__":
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
