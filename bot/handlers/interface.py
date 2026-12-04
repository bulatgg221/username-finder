import asyncio
import io
import json
import tempfile
import weakref
from contextlib import suppress
from pathlib import Path

from aiogram import Router
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile
from pydantic import ValidationError
from sqlalchemy import select

from bot.keyboards.inline import kb
from bot.middlewares.private import PrivateOnly
from core.scheduler import Scheduler
from database.models import Profile, User
from database.repository import prefs, record_error, user
from services.exporter import export

from .actions import accept, act, owner_only, profile_data
from .screens import owned, render


class Interface:
    def __init__(self, db, bot, checker, owner):
        self.db, self.bot, self.checker, self.owner = db, bot, checker, owner
        self.scheduler = Scheduler(db, checker)
        self.router = Router()
        self.locks = weakref.WeakValueDictionary()
        for observer, handler in [
            (self.router.message, self.message),
            (self.router.callback_query, self.callback),
        ]:
            observer.outer_middleware(PrivateOnly())
            observer.register(handler)

    def lock(self, uid):
        lock = self.locks.get(uid)
        if lock is None:
            lock = asyncio.Lock()
            self.locks[uid] = lock
        return lock

    async def draw(self, uid, note="", background=False):
        async with self.db.tx() as s:
            u = await user(s, uid)
            if u.banned:
                return
            if background and u.screen != "progress":
                return
            body, rows = await render(s, u, u.screen, self)
            panel = u.panel
        if note:
            body = note + "\n\n" + body
        markup = kb(rows)
        if panel:
            try:
                await self.bot.edit_message_text(
                    text=body, chat_id=uid, message_id=panel, reply_markup=markup
                )
                return
            except TelegramBadRequest as exc:
                msg = str(exc).lower()
                if "message is not modified" in msg:
                    return
                if background or not any(
                    e in msg
                    for e in (
                        "message to edit not found",
                        "message can't be edited",
                        "message_id_invalid",
                    )
                ):
                    raise
        if background:
            return
        sent = await self.bot.send_message(uid, body, reply_markup=markup)
        async with self.db.tx() as s:
            (await user(s, uid)).panel = sent.message_id

    async def file_action(self, uid, data):
        args = data.split(":")
        key = args[0]
        async with self.db.tx() as s:
            u = await user(s, uid)
            if u.banned:
                return
            p = prefs(u)
            if key == "backup":
                owner_only(u, self)
            elif key in ("copycfg", "profileout"):
                if key == "copycfg":
                    cfg, name = profile_data(u), "Мои фильтры"
                else:
                    r = await owned(s, Profile, uid, args[1])
                    cfg, name = r.config, r.title
                payload = json.dumps({"title": name, **cfg}, ensure_ascii=False, indent=2).encode()
        if key in ("copycfg", "profileout"):
            await self.bot.send_document(
                uid,
                BufferedInputFile(payload, filename="finder-profile.json"),
                caption="Копия настроек. Чтобы применить её, откройте Импорт → Профиль фильтров.",
            )
            return
        with tempfile.TemporaryDirectory() as tmp:
            if key == "backup":
                path = Path(tmp) / "finder-backup.sqlite3"
                await self.db.backup(path)
                caption = "Снимок базы. Секреты подключения хранятся отдельно."
            else:
                if (
                    len(args) != 3
                    or args[1] not in ("fav", "all")
                    or args[2] not in ("txt", "csv", "json")
                ):
                    raise ValueError("Неизвестный формат.")
                path = Path(tmp) / ("usernames." + args[2])
                n = await export(self.db, uid, p, args[2], path, args[1] == "fav")
                if not n:
                    raise ValueError("В выбранном списке пока нет записей.")
                caption = f"Записей: {n}."
            if path.stat().st_size > 48 * 1024 * 1024:
                import gzip
                import shutil

                compressed = path.with_suffix(path.suffix + ".gz")

                def pack():
                    with path.open("rb") as src, gzip.open(compressed, "wb") as out:
                        shutil.copyfileobj(src, out)

                await asyncio.to_thread(pack)
                path = compressed
            # Split very large exports/backups into ordered pieces below Bot API limits.
            size = 48 * 1024 * 1024
            if path.stat().st_size <= size:
                await self.bot.send_document(
                    uid, FSInputFile(path), caption=caption, protect_content=key == "backup"
                )
            else:
                with path.open("rb") as src:
                    part = 0
                    while chunk := src.read(size):
                        part += 1
                        await self.bot.send_document(
                            uid,
                            BufferedInputFile(chunk, filename=f"{path.name}.{part:03}"),
                            caption=caption + f" Часть {part}.",
                            protect_content=key == "backup",
                        )

    async def callback(self, event: CallbackQuery):
        uid = event.from_user.id
        key = event.data or "home"
        with suppress(TelegramBadRequest):
            await event.answer()
        async with self.lock(uid):
            try:
                async with self.db.tx() as s:
                    u = await user(s, uid)
                    if u.banned:
                        return
                    external = key.split(":")[0] in ("copycfg", "export", "profileout", "backup")
                    note = ""
                    if not external:
                        dest, note = await act(s, u, self, key)
                        if dest.startswith(("card:", "profile:", "watchcard:")):
                            await render(s, u, dest, self)
                        u.screen = dest
                if external:
                    await self.file_action(uid, key)
                else:
                    self.scheduler.signal.wake()
                    await self.draw(uid, note)
            except (ValueError, KeyError, IndexError) as exc:
                await self.explain(uid, exc)
            except Exception as exc:
                await self.failure(uid, exc)

    async def message(self, message):
        uid = message.from_user.id
        async with self.lock(uid):
            try:
                async with self.db.tx() as s:
                    u = await user(s, uid)
                    if u.banned:
                        return
                    prompt = u.prompt.split(":")[0]
                text = message.text or ""
                cmd = text.split(maxsplit=1)[0].split("@")[0] if text.startswith("/") else ""
                if cmd in ("/start", "/help", "/admin", "/id", "/cancel"):
                    dest = {"/help": "help", "/admin": "admin", "/id": "help"}.get(cmd, "home")
                    if dest == "admin" and uid != self.owner:
                        dest = "home"
                    async with self.db.tx() as s:
                        u = await user(s, uid)
                        u.screen, u.prompt = dest, ""
                    await self.draw(uid)
                    return
                if not prompt:
                    await self.draw(uid, "Выберите действие в меню ниже.")
                    return
                if message.document:
                    if prompt not in ("dict", "shared", "watchfile", "profilefile", "watch"):
                        raise ValueError("Для этого поля отправьте текст.")
                    doc = message.document
                    suffix = ".json" if prompt == "profilefile" else ".txt"
                    if not (doc.file_name or "").lower().endswith(suffix):
                        raise ValueError("Ожидается файл " + suffix)
                    if doc.file_size is None or doc.file_size > 262144:
                        raise ValueError("Максимальный размер файла 256 КБ.")
                    stream = io.BytesIO()
                    await self.bot.download(doc, destination=stream)
                    if stream.tell() > 262144 or len(stream.getbuffer()) > 262144:
                        raise ValueError("Слишком большой файл.")
                    try:
                        text = stream.getvalue().decode("utf-8-sig")
                    except UnicodeDecodeError:
                        raise ValueError("Пересохраните файл в UTF-8.") from None
                if not text.strip():
                    raise ValueError("Введите текст или воспользуйтесь кнопкой отмены.")
                async with self.db.tx() as s:
                    u = await user(s, uid)
                    if u.banned:
                        return
                    dest, note = await accept(s, u, self, text)
                    u.screen = dest
                self.scheduler.signal.wake()
                await self.draw(uid, note)
            except (ValueError, KeyError, IndexError) as exc:
                await self.explain(uid, exc)
            except Exception as exc:
                await self.failure(uid, exc)

    async def explain(self, uid, exc):
        if isinstance(exc, ValidationError):
            e = exc.errors(include_input=False)[0]
            message = e["msg"].removeprefix("Value error, ")
            if not any("а" <= ch.lower() <= "я" for ch in message):
                message = "Параметры не прошли проверку. Проверьте тип, длину и диапазон."
        elif type(exc) is ValueError:
            message = str(exc)
        else:
            message = "Запись устарела. Вернитесь в главное меню."
        await self.draw(uid, "⚠ " + message[:220])

    async def failure(self, uid, exc):
        await record_error(self.db, "Интерфейс", exc)
        if not isinstance(exc, (TelegramForbiddenError, TelegramRetryAfter)):
            with suppress(Exception):
                await self.bot.send_message(
                    uid, "Не удалось выполнить действие. Откройте /start и повторите."
                )

    async def progress_updates(self):
        from database.repository import latest

        last = {}
        while True:
            await asyncio.sleep(12)
            try:
                async with self.db.tx() as s:
                    viewers = (
                        await s.scalars(
                            select(User.id).where(User.screen == "progress", User.banned.is_(False))
                        )
                    ).all()
                last = {uid: v for uid, v in last.items() if uid in viewers}
                for uid in viewers:
                    async with self.lock(uid):
                        async with self.db.tx() as s:
                            job = await latest(s, uid)
                            sig = (
                                (
                                    job.id,
                                    job.state,
                                    job.checked,
                                    job.note,
                                    int(job.due) if job.note else 0,
                                )
                                if job
                                else None
                            )
                        if sig == last.get(uid):
                            continue
                        try:
                            await self.draw(uid, background=True)
                        except (TelegramForbiddenError, TelegramBadRequest):
                            async with self.db.tx() as s:
                                u = await user(s, uid)
                                u.screen = "home"
                        last[uid] = sig
                    await asyncio.sleep(0.15)
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except Exception as e:
                await record_error(self.db, "Обновление прогресса", e)
