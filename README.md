
# TWITCH CHAT RECORDER

Бот для **записи чата Twitch** в текстовые файлы. SHA256 и MD5 на каждую запись. Окно на `PySide6`, трей, автозапуск, режим без окна.

![Python](https://img.shields.io/badge/python-3.11%2B-blue?logo=python&logoColor=white)
![twitchio](https://img.shields.io/badge/twitchio-3.x-9146FF?logo=twitch&logoColor=white)
![GUI](https://img.shields.io/badge/GUI-PySide6-41CD52?logo=qt&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-success)
![Status](https://img.shields.io/badge/status-no%20mercy-red)

---

## ВОЗМОЖНОСТИ

- **Запись чата** построчно: `[2026-12-07 21:30:05] nickname: текст`
- **Мета-файл** `*.meta.jsonl` рядом с каждой записью: цвета ников и значки (бейджи) для просмотра чата в окне
- **SHA256 + MD5** готового файла. Считаются в отдельном потоке, бот не блокируется
- **Автозапись по эфиру**: бот опрашивает Helix API и включает запись, когда канал владельца уходит в live (`TWITCH_AUTO_RECORD`)
- **Автоудаление старых записей** по возрасту (`TWITCH_MAX_LOG_AGE_DAYS`, `0` = не удалять)
- **Чат-команды**: `!up`, `!rec`
- **Окно управления**: настройки `.env`, лог, список записей, встроенный просмотр чата с бейджами, темы
- **Трей**: закрытие окна не останавливает бота
- **Автоперезапуск** после сбоя с нарастающей паузой
- **Автозапуск с системой**: реестр Windows (`HKCU\...\Run`) / `~/.config/autostart` на Linux
- **Один экземпляр** на папку. Второй запуск поднимает окно первого
- **Режим без окна** для сервера, `systemd`, планировщика задач
- **Бот в отдельном процессе** (`spawn`). Падение бота не роняет окно
- Секреты только в `.env` (права `0600`) и `tokens.db` (права `0600`)

## КОМАНДЫ В ЧАТЕ

| Команда | Кто может | Действие |
|---------|-----------|----------|
| `!up`   | все       | Аптайм: `BOT UP 1H 2M 3S`. Идёт запись: добавляет `\| REC ON` |
| `!rec`  | владелец, стример, модераторы | Первый вызов: старт записи (`REC ON: <файл>`). Второй: стоп, имя файла, **SHA256**, **MD5** |

Остальным `!rec` отказывает. Без исключений.

## ФАЙЛЫ ЗАПИСЕЙ

Папка: `chat_logs/` (настраивается). Имя:

```
<канал>_<ГГГГ-ММ-ДД>_<ЧЧ-ММ-СС>[_N].txt          # текст чата
<канал>_<ГГГГ-ММ-ДД>_<ЧЧ-ММ-СС>[_N].meta.jsonl   # цвета, значки
```

`_N` добавляется, если файл с таким именем уже есть.

Хэши считаются от `.txt`. Изменил хоть байт: хэш не сойдётся.

## УСТАНОВКА

### 1. Требования

- Python **3.11+**
- Приложение в [Twitch Developer Console](https://dev.twitch.tv/console): **Client ID** и **Client Secret**
- Аккаунт **бота** и аккаунт **владельца** канала (могут совпадать)

### 2. Зависимости

```bash
git clone https://github.com/sQeezeTrv/Twitch-Chat-Recorder.git
cd <TwitchChatRecorder>

python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1

pip install twitchio asqlite python-dotenv PySide6
```

> [!NOTE]
> - `asqlite` не ставится с PyPI: `pip install git+https://github.com/Rapptz/asqlite.git`
> - `python-dotenv` необязателен: без него `.env` читается встроенным парсером. Ставь, так надёжнее.
> - `PySide6` нужен только окну. Для режима без окна (`core.py`, `service.py`) он не требуется.
> - `certifi` подхватывается автоматически, если установлен.

### 3. Приложение Twitch

1. Создай приложение в [консоли разработчика](https://dev.twitch.tv/console).
2. **OAuth Redirect URL**: `http://localhost:4343/oauth/callback`
3. Скопируй **Client ID**, сгенерируй **Client Secret**.
4. ID аккаунтов задавать не обязательно: достаточно логинов, бот найдёт ID сам (нужен `CLIENT_SECRET`).

### 4. Файл `.env`

Заполняется в окне программы или вручную. Недостающие ключи программа допишет сама.

| Переменная | Обязательна | По умолчанию | Описание |
|------------|:-----------:|--------------|----------|
| `TWITCH_CLIENT_ID` | да | — | Client ID приложения |
| `TWITCH_CLIENT_SECRET` | да | — | Client Secret. Без него токены умирают через ~4 часа, автозапись и поиск ID по нику не работают |
| `TWITCH_BOT_ID` | да* | — | Числовой ID бота |
| `TWITCH_OWNER_ID` | да* | — | Числовой ID владельца |
| `TWITCH_BOT_LOGIN` | — | — | Логин бота. Заменяет `BOT_ID` |
| `TWITCH_OWNER_LOGIN` | — | — | Логин владельца. Заменяет `OWNER_ID` |
| `TWITCH_AUTO_SAVE_IDS` | — | `true` | Записывать найденные ID обратно в `.env` |
| `TWITCH_AUTO_RECORD` | — | `false` | Автозапись, когда канал владельца в эфире |
| `TWITCH_STREAM_POLL_SEC` | — | `30` | Период опроса эфира, сек (минимум 10) |
| `TWITCH_MAX_LOG_AGE_DAYS` | — | `0` | Удалять записи старше N дней. `0` = никогда |
| `TWITCH_RECORDINGS_DIR` | — | `chat_logs` | Папка записей. Относительный путь считается от папки проекта |
| `TWITCH_AUTH_BASE` | — | `http://localhost:4343/oauth` | Адрес OAuth-страницы бота |
| `TWITCH_LOG_FILE` | — | `bot.log` | Файл лога (ротация 1 МБ × 3). `off` / `none` / `0` — отключить |

\* ID **или** логин. Логин работает только вместе с `CLIENT_ID` и `CLIENT_SECRET`.

> [!WARNING]
> **Не публикуй `.env`, `tokens.db`, `bot.log`.** Там секреты и токены. В `.gitignore`:
>
> ```gitignore
> .env
> tokens.db
> bot.log*
> control/
> chat_logs/
> __pycache__/
> .venv/
> ```
>
> Секрет утёк: **Reset Secret** в консоли Twitch. Сразу.

## ЗАПУСК

| Режим | Команда |
|-------|---------|
| Окно | `python gui.py` |
| Окно, скрыто в трее | `python gui.py --minimized` |
| Окно + сразу запустить бота | `python gui.py --start` |
| Без окна, с автоперезапуском | `python gui.py --headless` или `python service.py` |
| Без окна, голое ядро (без автоперезапуска) | `python core.py` |

Ключи комбинируются. `--minimized` используется автозапуском с системой.

### Первая авторизация (OAuth)

В `tokens.db` токенов нет, в логе появятся ссылки:

1. Ссылка для **бота**. Логин **аккаунтом бота**. Права: `user:read:chat user:write:chat user:bot`.
2. Ссылка для **владельца**. Логин **аккаунтом владельца канала**. Права: `channel:bot`.

Токены ложатся в `tokens.db`, дальше подхватываются сами. В логе: «Токены бота и владельца найдены».

Токен не принят Twitch: в логе будет причина и требование повторной авторизации.

## ОКНО УПРАВЛЕНИЯ

- Редактор `.env`, сохранение одной кнопкой. Пока бот работает, поля заблокированы: изменения применяются при следующем запуске
- Вкладка **«Лог»**: живой лог, подсветка предупреждений и ошибок, очистка из контекстного меню
- Вкладка **«Записи чата»**: список файлов, хэши, чтение чата с цветами и бейджами (во вкладке или отдельном окне), открыть в папке, копировать путь / SHA256, удалить
- Кнопки **«Запись»** / **«Стоп»**: ручной старт и остановка записи чата владельца без команд в чате
- Меню: **Файл**, **Бот**, **Вид** (темы), **Фон** (автозапуск, автоперезапуск, автостарт бота), **Справка**
- Закрытие окна сворачивает программу в трей. Полный выход: **Файл → Выход** или **«Выход»** в меню значка
- Остановка бота: сначала мягко (файлы закрываются, хэши пишутся в лог), через 10 секунд — принудительно

## АРХИТЕКТУРА

```mermaid
flowchart LR
    subgraph GUIProc["Процесс окна"]
        GUI["gui.py<br/>PySide6 + трей"] --> Svc["service.py<br/>BotService"]
        Svc --> Runner["runner.py<br/>BotRunner"]
        LQ[("log_queue")] --> GUI
    end
    subgraph BotProc["Процесс бота (spawn)"]
        Entry["_child_bot_entry"] --> Run["run_bot()"]
        Run --> Bot["bot.py<br/>Bot (AutoBot)"]
        Bot --> Rec["rec.py<br/>RecorderCommands<br/>!up / !rec / автозапись"]
        Run --> Auth["auth.py"]
        Rec --> Helix["helix.py<br/>Helix API"]
    end
    Runner -- "Process + Event(stop)" --> Entry
    Entry -- "IPC: log + счётчик записей" --> LQ
    GUI -- "control/*.cmd<br/>start / stop" --> Rec
    Bot <--> DB[("tokens.db")]
    Rec --> Files[("chat_logs/*.txt<br/>*.meta.jsonl")]
    Run --> Env[(".env")]
```

- Бот живёт в **отдельном процессе** со своим main thread и event loop. Сигналы (`SIGINT`, `SIGTERM`, `SIGBREAK`) работают штатно.
- Логи `ChatRecorder` и `twitchio` идут через IPC-очередь в `log_queue`, окно забирает их по таймеру.
- Остановка: `stop_event` → отмена главной задачи → `close_all()` закрывает записи и пишет хэши.
- Кнопки «Запись» / «Стоп» кладут файлы-команды в `control/`, бот опрашивает папку каждые 0.5 сек.
- Хэши считаются через `asyncio.to_thread`.
- Все пути строятся от папки проекта (или от папки EXE при сборке PyInstaller). Окно без консоли не падает на `print`: пустые `stdout`/`stderr` подставляются.

## СТРУКТУРА ПРОЕКТА

```
.
├── gui.py          # окно PySide6, трей, просмотр чата, точка входа
├── service.py      # BotService (автоперезапуск), InstanceLock, Autostart, run_headless
├── core.py         # фасад над модулями ядра + запуск без окна
│
├── paths.py        # BASE_DIR, .env, tokens.db, control/; защита std-потоков
├── config.py       # Settings, разбор и запись .env, константы
├── helix.py        # Helix API: app-токен, ID по логину, статус эфира, бейджи
├── setup.py        # лог-очередь, обработчики, файл лога с ротацией, IPC-счётчик
├── control.py      # команды start/stop через папку control/
├── database.py     # SQLite-хранилище OAuth-токенов
├── auth.py         # scope'ы и ссылки OAuth в лог
├── rec.py          # запись чата, !up / !rec, автозапись, meta, хэши
├── bot.py          # класс Bot: AutoBot + EventSub, сохранение токенов
├── runner.py       # run_bot, _child_bot_entry, BotRunner
│
├── .env            # настройки (локально, в git не попадает)
├── tokens.db       # токены OAuth (создаётся при первом запуске)
├── bot.log         # лог с ротацией
├── control/        # временные файлы-команды
└── chat_logs/      # записи чата
```

> [!NOTE]
> `core.py` реэкспортирует всё ядро: `from core import *` даёт то, что нужно `service.py` и `gui.py`. Порядок импортов в нём важен: `paths` первым.

## ЧАСТЫЕ ПРОБЛЕМЫ

| Симптом | Решение |
|---------|---------|
| `ModuleNotFoundError: PySide6` | `pip install PySide6` |
| Бот молчит, в логе просьба авторизоваться | Открой ссылки OAuth из лога |
| Токены умирают через ~4 часа | Пустой `TWITCH_CLIENT_SECRET` |
| Не найден ID по логину | Нужны `CLIENT_ID` + `CLIENT_SECRET`. Проверь написание логина |
| Redirect URL mismatch | Адрес в консоли Twitch = `TWITCH_AUTH_BASE` + `/callback` |
| `!rec` отказывает | Только владелец, стример, модераторы |
| Автозапись не включается | Заполни `CLIENT_SECRET`, включи `TWITCH_AUTO_RECORD`, проверь, что владелец реально в эфире |
| Второй запуск «ничего не делает» | Так и задумано: он поднимает окно уже запущенного экземпляра |
| Нет окна после запуска | Программа в трее. Или запущена с `--minimized` |
| Linux: нет значка в трее | Окно уходит в панель задач, это нормально |

## АВТОРЫ

- **sQeezeTrv**: идея, исходный код бота, постановка задач
- **[Claude](https://www.anthropic.com/claude)** (Anthropic): соавтор. Вынес настройки в `.env`, написал интерфейс, запуск бота в отдельном процессе, потокобезопасные логи, документацию
- **[DeepSeek](https://www.deepseek.com)** (High-Flyer): соавтор. Разбил монолит на модули, исправил ошибки, улучшил интерфейс.

```
Co-authored-by: Claude <noreply@anthropic.com>
Co-authored-by: DeepSeek <noreply@deepseek.com>

```
