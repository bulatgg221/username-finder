import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramRetryAfter,
)
from aiogram.methods import GetChat
from telethon import errors, functions

from core.checker import Checker
from database.repository import set_value


def bot(answer=None, exc=None):
    return SimpleNamespace(id=10, get_chat=AsyncMock(return_value=answer, side_effect=exc))


class MT:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def is_connected(self):
        return True

    async def __call__(self, request):
        self.calls.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize(
    "out,expected",
    [
        (True, "free"),
        (False, "unknown"),
        (errors.UsernameInvalidError(None), "invalid"),
        (errors.UsernameOccupiedError(None), "taken"),
        (errors.UsernamePurchaseAvailableError(None), "collect"),
    ],
)
async def test_mt(db, out, expected):
    c = Checker(db, bot(), MT(out), 221)
    v = await c.check("sample", "mt")
    assert v.status == expected


async def test_missing_chat_never_free(db):
    c = Checker(db, bot(exc=TelegramBadRequest(GetChat(chat_id="@example"), "chat not found")))
    assert (await c.check("sample", "bot")).status == "unknown"


async def test_caching_and_isolation(db):
    api = bot(SimpleNamespace(type="channel"))
    c = Checker(db, api, MT(True), 221)
    assert (await c.check("sample", "bot")).status == "taken"
    assert (await c.check("sample", "bot")).status == "taken"
    assert (await c.check("sample", "mt")).status == "free"
    assert api.get_chat.await_count == 1
    assert (await c.check("sample", "bot", fresh=True)).status == "wait"


@pytest.mark.parametrize("mode", ["bot", "mt"])
async def test_flood_survives_restart(db, mode):
    api = bot(exc=TelegramRetryAfter(GetChat(chat_id="@example"), "retry", 120))
    mt = MT(errors.FloodWaitError(None, capture=120))
    c = Checker(db, api, mt, 221)
    v = await c.check("sample", mode)
    assert v.status == "wait" and v.retry > time.time() + 119
    new = Checker(db, api, mt, 221)
    v2 = await new.check("second", mode, fresh=True)
    assert v.retry == v2.retry
    assert (len(mt.calls) if mode == "mt" else api.get_chat.await_count) == 1


async def test_concurrent_calls_share_gate(db):
    api = bot(SimpleNamespace(type="channel"))
    c = Checker(db, api)
    v = await asyncio.gather(*(c.check(n, "bot") for n in ["alpha", "bravo", "delta"]))
    assert sorted(x.status for x in v) == ["taken", "wait", "wait"]
    assert api.get_chat.await_count == 1


async def test_short_name_two_paced_requests(db):
    mt = MT(errors.UsernameNotOccupiedError(None))
    c = Checker(db, bot(), mt, 221)
    assert (await c.check("abcd", "mt")).status == "wait"
    assert isinstance(mt.calls[0], functions.contacts.ResolveUsernameRequest)
    mt.answer = errors.UsernamePurchaseAvailableError(None)
    async with db.tx() as s:
        await set_value(s, "gate:mt:221", 0)
    c = Checker(db, bot(), mt, 221)
    assert (await c.check("abcd", "mt")).status == "collect"
    assert isinstance(mt.calls[1], functions.account.CheckUsernameRequest)


async def test_short_never_free(db):
    c = Checker(db, bot(), MT(True), 221)
    assert await c.mt_check("abcd", True) == (
        "unknown",
        "Короткое имя: Telegram не подтвердил предложение Fragment",
    )


async def test_own_username(db):
    mt = MT(True)
    c = Checker(db, bot(), mt, 221, ["MyName"])
    assert (await c.check("myname", "mt")).status == "taken"
    assert len(mt.calls) == 1 and isinstance(mt.calls[0], functions.contacts.ResolveUsernameRequest)
