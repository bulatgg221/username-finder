import asyncio
import time
from datetime import datetime, timezone

from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import delete, select

from database.models import Notice, User
from database.repository import prefs, record_error, set_value, setting


def enqueue(s, u, r, label, kind):
    p = prefs(u)
    if kind != "manual" and (p["notify"] == "off" or (kind == "found" and r.score < p["threshold"])):
        return
    due = time.time() + (45 if p["notify"] == "batch" and kind != "manual" else 0)
    s.add(
        Notice(
            uid=u.id,
            name=r.name,
            rid=r.id,
            label=label,
            score=r.score,
            category=r.category,
            kind=kind,
            observed=r.checked,
            due=due,
        )
    )


def result_keys(rid, name):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔗 Открыть", url="https://t.me/" + name),
                InlineKeyboardButton(text="⭐ Избранное", callback_data=f"star:{rid}"),
            ],
            [
                InlineKeyboardButton(text="🔄 Проверить повторно", callback_data=f"again:{rid}"),
                InlineKeyboardButton(text="Карточка", callback_data=f"card:{rid}"),
            ],
        ]
    )


async def deliver(db, bot):
    async with db.tx() as s:
        now = time.time()
        if await setting(s, "send_wait", 0) > now:
            return False
        first = await s.scalar(
            select(Notice).where(Notice.due <= now).order_by(Notice.due, Notice.id).limit(1)
        )
        if not first:
            return False
        u = await s.get(User, first.uid)
        if u.banned or (prefs(u)["notify"] == "off" and first.kind != "manual"):
            await s.delete(first)
            return True
        batch = prefs(u)["notify"] == "batch" and first.kind != "manual"
        items = [first]
        if batch:
            items = (
                await s.scalars(
                    select(Notice)
                    .where(Notice.uid == u.id, Notice.kind != "manual", Notice.due <= now + 45)
                    .order_by(Notice.id)
                    .limit(12)
                )
            ).all()
        ids = [v.id for v in items]
    first = items[0]
    if len(items) == 1:
        title = {
            "found": "🎉 Найден свободный юзернейм",
            "change": "📡 Статус изменился",
            "manual": "🔄 Повторная проверка",
        }[first.kind]
        body = f"{title}\n\n@{first.name}\n{first.label}\n{first.score}/100 · {first.category} · {len(first.name)} симв."
        at = datetime.fromtimestamp(first.observed, timezone.utc).strftime("%d.%m %H:%M UTC")
        body += "\nПроверено " + at
        if first.kind == "found" and first.label.startswith("💎"):
            body = body.replace("🎉 Найден свободный юзернейм", "💎 Найден коллекционный юзернейм", 1)
        kb = result_keys(first.rid, first.name)
    else:
        body = "📬 Подборка результатов\n\n" + "\n".join(
            f"@{v.name} · {v.label} · {v.score}/100" for v in items
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="📂 Результаты", callback_data="results")]]
        )
    try:
        await bot.send_message(first.uid, body, reply_markup=kb)
    except TelegramRetryAfter as e:
        async with db.tx() as s:
            await set_value(s, "send_wait", time.time() + e.retry_after + 1)
        return False
    except TelegramForbiddenError:
        async with db.tx() as s:
            await s.execute(delete(Notice).where(Notice.uid == first.uid))
        return True
    async with db.tx() as s:
        await s.execute(delete(Notice).where(Notice.id.in_(ids)))
    return True


async def sender(db, bot):
    while True:
        try:
            await asyncio.sleep(0.25 if await deliver(db, bot) else 2)
        except Exception as e:
            await record_error(db, "Уведомление", e)
            await asyncio.sleep(15)
