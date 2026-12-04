from types import SimpleNamespace
from unittest.mock import AsyncMock

from bot.handlers.actions import accept
from core.checker import Checker
from database.models import Watch
from database.repository import user
from services.telegram import attach_mt


async def test_configured_session_becomes_available(db):
    mt = SimpleNamespace(
        connect=AsyncMock(),
        get_me=AsyncMock(
            return_value=SimpleNamespace(
                id=221,
                bot=False,
                username="Current",
                usernames=[SimpleNamespace(username="Second", active=True)],
            )
        ),
    )
    checker = Checker(db, SimpleNamespace(id=2))
    await attach_mt(db, checker, mt)
    assert checker.scopes["mt"] == "mt:221" and checker.mt is mt
    assert checker.own_names == {"current", "second"}


async def test_changed_monitor_interval_updates_existing_schedule(db):
    async with db.tx() as s:
        u = await user(s, 2)
        u.prompt = "interval"
        item = Watch(uid=2, name="example", mode="bot", checked_at=100, due=999999)
        s.add(item)
        await s.flush()
        await accept(s, u, SimpleNamespace(owner=10), "120")
        await s.refresh(item)
        assert item.due == 7300
