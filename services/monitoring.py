import re

from sqlalchemy import select

from core.filters import shape_ok
from database.models import History, Watch
from database.repository import LIMITS, prefs, setting


def normalize(raw):
    raw = re.sub(r"^(?:https?://)?t\.me/", "", raw.strip().lower()).strip("/").removeprefix("@")
    if not shape_ok(raw):
        raise ValueError("Некорректное имя. Пример: @frost или t.me/frost.")
    return raw


async def add_watch(s, u, names):
    unique = set(names)
    existing = set((await s.scalars(select(Watch.name).where(Watch.uid == u.id))).all())
    new = sorted(unique - existing)
    limit = (await setting(s, "limits", LIMITS))["watch"]
    if len(new) + len(existing) > limit:
        raise ValueError(f"Лимит мониторинга: {limit}. Уже в списке: {len(existing)}.")
    for name in new:
        s.add(Watch(uid=u.id, name=name, mode=prefs(u)["mode"]))
    return len(new)


def transition(s, watch, status, at):
    watch.checked_at = at
    if watch.last == status:
        return ""
    previous = watch.last
    s.add(History(watch=watch.id, at=at, old=previous, new=status))
    watch.last = status
    return previous
