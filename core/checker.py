import asyncio
import time
from dataclasses import dataclass

from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from telethon import errors, functions

from database.models import Cache, Setting
from database.repository import LIMITS, record_error, set_value, setting

from .filters import shape_ok

STATUS = {
    "free": "🟢 Свободен",
    "taken": "🔴 Занят",
    "collect": "💎 Коллекционный",
    "unknown": "⚪ Не подтверждён",
    "invalid": "⛔ Недопустимый",
    "wait": "🟡 Ожидание",
}
MODES = {"bot": "Bot API", "mt": "MTProto"}


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str
    at: float
    retry: float = 0


class Checker:
    def __init__(self, db, bot, mt=None, mt_id=0, own_names=()):
        self.db, self.bot, self.mt = db, bot, mt
        self.scopes = {"bot": f"bot:{bot.id}", "mt": f"mt:{mt_id}"}
        self.own_names = {x.lower() for x in own_names if x}
        self.locks = {k: asyncio.Lock() for k in MODES}

    async def check(self, name, mode, fresh=False):
        now = time.time()
        if not shape_ok(name):
            return Verdict("invalid", "Недопустимая форма имени", now)
        if mode == "mt" and not self.mt:
            return Verdict("wait", "Сессия MTProto отключена", now, now + 60)
        scope = self.scopes[mode]
        async with self.locks[mode]:
            now = time.time()
            async with self.db.tx() as s:
                cached = await s.get(Cache, (scope, name))
                if (
                    not fresh
                    and cached
                    and now - cached.checked < (60 if cached.status in ("free", "unknown") else 600)
                ):
                    return Verdict(cached.status, cached.reason, cached.checked)
                until = await setting(s, "gate:" + scope, 0)
                if until > now:
                    return Verdict("wait", "Интервал между запросами", now, until)
                gap = (await setting(s, "limits", LIMITS))["gap"]
                await set_value(s, "gate:" + scope, now + gap)
                stage_key = "short:" + scope + ":" + name
                purchase_probe = (
                    mode == "mt"
                    and (len(name) < 5 or name in self.own_names)
                    and bool(await setting(s, stage_key, False))
                )
                await set_value(s, "api_calls", 1 + await setting(s, "api_calls", 0))
            try:
                async with asyncio.timeout(28):
                    status, reason = await (
                        self.bot_check(name) if mode == "bot" else self.mt_check(name, purchase_probe)
                    )
            except (errors.FloodWaitError, TelegramRetryAfter) as exc:
                delay = getattr(exc, "seconds", getattr(exc, "retry_after", 60))
                return await self.hold(scope, max(gap, delay + 1), "Ограничение Telegram")
            except (
                TimeoutError,
                OSError,
                ConnectionError,
                TelegramNetworkError,
                TelegramServerError,
                errors.ServerError,
            ) as exc:
                await record_error(self.db, "Сеть проверки", exc)
                return await self.hold(scope, max(30, gap), "Ошибка соединения · повтор позже")
            except (errors.UnauthorizedError, TelegramAPIError) as exc:
                await record_error(self.db, "Доступ к API", exc)
                return await self.hold(scope, 300, "Проверка подключения: " + type(exc).__name__)
            except errors.RPCError as exc:
                # Unknown RPC errors never indicate availability.
                status, reason = "unknown", "Ответ MTProto: " + type(exc).__name__
            at = time.time()
            if status == "probe":
                async with self.db.tx() as s:
                    await set_value(s, stage_key, True)
                    until = await setting(s, "gate:" + scope, now + gap)
                return Verdict("wait", "Ожидание уточняющего ответа MTProto", at, until)
            async with self.db.tx() as s:
                if purchase_probe:
                    flag = await s.get(Setting, stage_key)
                    if flag:
                        await s.delete(flag)
                await s.merge(Cache(scope=scope, name=name, status=status, reason=reason, checked=at))
            return Verdict(status, reason, at)

    async def hold(self, scope, delay, reason):
        now = time.time()
        async with self.db.tx() as s:
            until = max(await setting(s, "gate:" + scope, 0), now + delay)
            await set_value(s, "gate:" + scope, until)
        return Verdict("wait", reason, now, until)

    async def bot_check(self, name):
        try:
            chat = await self.bot.get_chat("@" + name)
        except (TelegramBadRequest, TelegramForbiddenError):
            return "unknown", "getChat не подтвердил публичный чат"
        if chat.type in ("channel", "supergroup"):
            return "taken", "getChat нашёл публичный чат"
        return "unknown", "Тип чата не подтверждает статус"

    async def mt_check(self, name, purchase_probe=False):
        try:
            if not self.mt.is_connected():
                await self.mt.connect()
            if (len(name) < 5 or name in self.own_names) and not purchase_probe:
                await self.mt(functions.contacts.ResolveUsernameRequest(name))
                return "taken", "contacts.resolveUsername нашёл владельца"
            available = await self.mt(functions.account.CheckUsernameRequest(name))
            if len(name) < 5:
                return "unknown", "Короткое имя: Telegram не подтвердил предложение Fragment"
            if available is True:
                return "free", "account.checkUsername → True"
            return "unknown", "account.checkUsername → False, причина не указана"
        except errors.UsernamePurchaseAvailableError:
            return "collect", "USERNAME_PURCHASE_AVAILABLE · Fragment"
        except errors.UsernameOccupiedError:
            return "taken", "USERNAME_OCCUPIED"
        except (errors.UsernameInvalidError, errors.UsernameNotOccupiedError) as exc:
            if (len(name) < 5 or name in self.own_names) and not purchase_probe:
                return "probe", "Проверить ответ о продаже"
            if len(name) < 5:
                return "unknown", "Доступность короткого имени для покупки не подтверждена"
            if isinstance(exc, errors.UsernameNotOccupiedError):
                return "unknown", "Занятость не подтверждена"
            return "invalid", "Telegram отклонил имя"
