import csv
import io
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from bot.handlers.actions import accept, act
from bot.handlers.screens import render
from bot.keyboards.inline import kb
from core.checker import Verdict
from core.scheduler import Scheduler, start_job
from database.models import History, Job, Notice, Profile, Result, Seen, Watch
from database.repository import Store, count, latest, prefs, setting, user
from services.exporter import export
from services.monitoring import add_watch
from services.notifications import deliver

APP = SimpleNamespace(owner=1, checker=SimpleNamespace(mt=None))


class Answer:
    def __init__(self):
        self.status = "free"
        self.calls = []

    async def check(self, n, mode, fresh=False):
        self.calls.append((n, mode, fresh))
        return Verdict(self.status, "test", time.time())


async def test_recovery_pause_retains_candidate_and_export(db, tmp_path):
    async with db.tx() as s:
        u = await user(s, 12)
        u.filters = {"target": 2, "mask": "aaaaL", "low": 5, "high": 5}
        j = await start_job(s, u)
        jid = j.id
    api = Answer()
    one = Scheduler(db, api)
    reserved = await one.reserve(Job)
    assert reserved.name
    db2 = Store(db.path)
    await db2.open()
    two = Scheduler(db2, api)
    try:
        async with db2.tx() as s:
            await act(s, await user(s, 12), APP, "pause")
        assert not await two.step()
        async with db2.tx() as s:
            await act(s, await user(s, 12), APP, "resume")
        assert await two.step()
        async with db2.tx() as s:
            j = await s.get(Job, jid)
            j.due = 0
        assert await two.step()
        async with db2.tx() as s:
            j = await s.get(Job, jid)
            assert j.state == "done" and j.counts == {"free": 2}
            assert await count(s, Seen) == 2 and await count(s, Result) == 2
            u = await user(s, 12)
            result = await s.scalar(select(Result).limit(1))
            await act(s, u, APP, f"star:{result.id}")
            p = prefs(u)
        assert reserved.name == api.calls[0][0] != api.calls[1][0]
        for fmt in ("txt", "csv", "json"):
            path = tmp_path / ("out." + fmt)
            assert await export(db2, 12, p, fmt, path) == 2
            body = path.read_text("utf-8-sig")
            if fmt == "json":
                assert len(json.loads(body)) == 2
            if fmt == "csv":
                assert len(list(csv.DictReader(io.StringIO(body)))) == 2
        assert await export(db2, 12, p, "txt", tmp_path / "fav.txt", True) == 1
        snap = tmp_path / "backup.sqlite3"
        await db2.backup(snap)
        import sqlite3

        with sqlite3.connect(snap) as copied:
            assert copied.execute("select count(*) from results").fetchone() == (2,)
    finally:
        await db2.engine.dispose()


async def test_monitor_history_and_notifications(db):
    api = Answer()
    worker = Scheduler(db, api)
    async with db.tx() as s:
        u = await user(s, 12)
        assert await add_watch(s, u, ["tester", "tester"]) == 1
    api.status = "taken"
    assert await worker.step()
    async with db.tx() as s:
        w = await s.scalar(select(Watch))
        w.due = 0
        assert await count(s, History) == 1 and await count(s, Notice) == 0
    api.status = "free"
    assert await worker.step()
    async with db.tx() as s:
        assert await count(s, History) == 2 and await count(s, Notice) == 1
        assert (await s.scalar(select(Watch))).last == "free"
        assert await add_watch(s, await user(s, 12), ["tester"]) == 0
    bot = SimpleNamespace(send_message=AsyncMock())
    assert await deliver(db, bot)
    assert "Статус изменился" in bot.send_message.await_args.args[1]


async def test_profiles_routes_ownership_and_admin(db):
    async with db.tx() as s:
        u = await user(s, 11)
        for raw, value in [
            ("category", "Музыка = jazz beat"),
            ("target", "10"),
            ("dict", "джаз rhythm"),
            ("profile", "Jazz"),
        ]:
            await act(s, u, APP, "ask:" + raw)
            screen, _ = await accept(s, u, APP, value)
        rec = await s.scalar(select(Profile))
        assert screen == f"profile:{rec.id}"
        await act(s, u, APP, f"ask:duplicate:{rec.id}")
        await accept(s, u, APP, "Jazz copy")
        await act(s, u, APP, f"ask:rename:{rec.id}")
        await accept(s, u, APP, "Музыка")
        await act(s, u, APP, "theme:0")
        await act(s, u, APP, f"apply:{rec.id}")
        assert u.filters["theme"] == "Музыка"
        other = await user(s, 22)
        for action in [
            f"apply:{rec.id}",
            f"do:delprofile:{rec.id}",
            "ask:limits",
            "do:stopall",
            "admin",
        ]:
            with pytest.raises(ValueError):
                await act(s, other, APP, action)
        await act(s, u, APP, f"do:delprofile:{rec.id}")
        assert await count(s, Profile) == 1
        boss = await user(s, 1)
        await act(s, boss, APP, "ask:ban")
        await accept(s, boss, APP, "11")
        assert u.banned


@pytest.mark.parametrize(
    "screen",
    [
        "home",
        "help",
        "filters",
        "length",
        "features",
        "themes",
        "generator",
        "algorithms",
        "sources",
        "preview",
        "results",
        "favorites",
        "sort:results",
        "statuses",
        "exports",
        "xfav",
        "imports",
        "watches",
        "profiles",
        "settings",
        "mode",
        "stats",
        "progress",
        "admin",
        "errors",
    ],
)
async def test_screens_and_callback_sizes(db, screen):
    async with db.tx() as s:
        u = await user(s, 1)
        text, rows = await render(s, u, screen, APP)
        assert text and len(text) <= 4096
        for row in kb(rows).inline_keyboard:
            for b in row:
                assert b.text and (b.url or 0 < len(b.callback_data.encode()) <= 64)


async def test_block_stop_and_job_isolation(db):
    api = Answer()
    worker = Scheduler(db, api)
    async with db.tx() as s:
        u = await user(s, 2)
        j = await start_job(s, u)
        assert (await start_job(s, u)).id == j.id
        await add_watch(s, u, ["tester"])
    work = await worker.reserve(Job)
    async with db.tx() as s:
        boss = await user(s, 1)
        await act(s, boss, APP, "do:stopall")
    await worker.finish(work, Verdict("free", "test", time.time()))
    assert not await worker.step()
    async with db.tx() as s:
        assert not await count(s, Result) and not await setting(s, "monitor_on", True)
        await act(s, await user(s, 1), APP, "monitoron")
    assert await worker.step()


async def test_constrained_mask_exhaustion(db):
    api = Answer()
    worker = Scheduler(db, api)
    async with db.tx() as s:
        u = await user(s, 1)
        u.filters = {"mask": "frost", "target": 4}
        await start_job(s, u)
    assert await worker.step()
    async with db.tx() as s:
        (await latest(s, 1)).due = 0
    assert await worker.step()
    async with db.tx() as s:
        j = await latest(s, 1)
        assert j.state == "done" and j.checked == 1 and j.note == "Перебор завершён"
