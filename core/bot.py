"""Класс бота: EventSub-подписки, сохранение токенов, регистрация RecorderCommands."""

from __future__ import annotations

import logging
import time

from twitchio import eventsub
from twitchio.ext import commands

from .config import Settings
from .rec import RecorderCommands

LOGGER = logging.getLogger("ChatRecorder")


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
        await self.recorder.start_control_loop()
        if self.settings.auto_record:
            await self.recorder.start_auto_record_loop()

    async def event_oauth_authorized(self, payload):
        try:
            await self.add_token(payload.access_token, payload.refresh_token)
        except Exception:
            LOGGER.exception("OAuth: не удалось добавить/сохранить токен")
            return

        user_id = str(getattr(payload, "user_id", "") or "")
        bot_id = str(self.bot_id)
        if not user_id or user_id == bot_id:
            return

        subscriptions = [
            eventsub.ChatMessageSubscription(
                broadcaster_user_id=user_id,
                user_id=bot_id,
            )
        ]

        result = await self.multi_subscribe(subscriptions)
        if result.errors:
            LOGGER.error("EventSub errors: %s", result.errors)
        else:
            LOGGER.info("EventSub: подписка на чат канала %s оформлена.", user_id)

    async def add_token(self, token, refresh):
        result = await super().add_token(token, refresh)

        # Разные версии twitchio возвращают разные объекты: пробуем оба варианта.
        user_id = (
            getattr(result, "user_id", None)
            or getattr(result, "id", None)
        )
        if not user_id:
            LOGGER.warning(
                "add_token: не удалось определить user_id из ответа twitchio (%r) — токен не сохранён в БД.",
                type(result).__name__,
            )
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
        LOGGER.info(
            "Бот авторизован: bot_id=%s owner_id=%s",
            self.bot_id, self.settings.owner_id or "—",
        )
