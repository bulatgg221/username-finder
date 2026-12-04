"""Local HTTP contract tests with the real aiogram dispatcher and a disposable SQLite file."""

import json

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.types import Update
from aiohttp import web
from sqlalchemy import select

from bot.handlers.interface import Interface
from core.checker import Checker
from database.models import Notice, Profile, Result
from database.repository import count, latest


async def test_menu_to_search_through_http(db):
    calls = []
    chat = {"id": 314, "type": "private", "first_name": "Тест"}
    actor = {"id": 314, "is_bot": False, "first_name": "Тест"}

    async def http(req):
        method = req.match_info["method"]
        fields = await req.post()
        calls.append((method, dict(fields)))
        if method == "getChat":
            return web.json_response(
                {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"},
                status=400,
            )
        if method in ("sendMessage", "editMessageText"):
            result = {"message_id": 82, "date": 1800000000, "chat": chat, "text": fields["text"]}
        else:
            result = True
        return web.json_response({"ok": True, "result": result})

    api = web.Application()
    api.router.add_post("/bot{token}/{method}", http)
    runner = web.AppRunner(api)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    session = AiohttpSession(api=TelegramAPIServer.from_base(f"http://127.0.0.1:{port}"))
    bot = Bot("123456:local_test_only", session=session)
    app = Interface(db, bot, Checker(db, bot), 314)
    dp = Dispatcher()
    dp.include_router(app.router)
    seq = 0

    async def feed(text, callback=False):
        nonlocal seq
        seq += 1
        m = {"message_id": seq, "date": 1800000000, "chat": chat, "from": actor, "text": text}
        payload = (
            {
                "callback_query": {
                    "id": str(seq),
                    "from": actor,
                    "message": {**m, "message_id": 82},
                    "chat_instance": "abc",
                    "data": text,
                }
            }
            if callback
            else {"message": m}
        )
        await dp.feed_update(bot, Update.model_validate({"update_id": seq, **payload}))

    try:
        await feed("/start")
        markup = json.loads(calls[-1][1]["reply_markup"])
        assert len([b for row in markup["inline_keyboard"] for b in row]) == 11
        await feed("filters", True)
        await feed("ask:mask", True)
        await feed("frost")
        await feed("generator", True)
        await feed("ask:target", True)
        await feed("1")
        await feed("start", True)
        assert await app.scheduler.step()
        await feed("progress", True)
        assert "100.0%" in calls[-1][1]["text"]
        async with db.tx() as s:
            j = await latest(s, 314)
            assert j.state == "done" and j.counts == {"unknown": 1}
            r = await s.scalar(select(Result))
            assert r.name == "frost" and r.status == "unknown" and not await count(s, Notice)
        for callback in (
            "results",
            f"card:{r.id}:results:0",
            f"star:{r.id}",
            f"follow:{r.id}",
            "favorites",
            "watches",
        ):
            await feed(callback, True)
        await feed("ask:profile", True)
        await feed("Первый поиск")
        await feed("/admin")
        assert "Управление ботом" in calls[-1][1]["text"]
        async with db.tx() as s:
            assert (await s.get(Result, r.id)).fav and await count(s, Profile) == 1
        assert sum(k == "sendMessage" for k, d in calls) == 1
        assert sum(k == "getChat" for k, d in calls) == 1
    finally:
        await bot.session.close()
        await runner.cleanup()
