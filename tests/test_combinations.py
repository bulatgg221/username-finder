import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import select

from core.filters import Filters
from core.generator import Generator
from core.lexicon import Lexicon
from database.models import Notice, Result
from database.repository import count, user
from services.notifications import deliver, enqueue


def test_mask_combines_words_and_affixes_without_blind_sampling():
    g = Generator(
        Filters(mask="LLLLLLLLD", digits=True, low=9, high=9, prefix="ton", must=["ice"]), Lexicon(), 44
    )
    names = [n for i in range(20) if g.evaluate(n := g.make(i))]
    assert len(names) > 10
    assert all(n.startswith("ton") and "ice" in n and n[-1].isdigit() for n in names)


def test_mask_plus_exact_dictionary():
    f = Filters(low=5, high=5, features=["word"], mask="LLoLL", sources=["custom"])
    g = Generator(f, Lexicon(custom=["frost", "crisp"]), 99)
    assert [n for i in range(g.bounds) if g.evaluate(n := g.make(i))] == ["frost"]


async def test_digest_threshold_and_explicit_rechecks(db):
    async with db.tx() as s:
        u = await user(s, 44)
        u.prefs = {"threshold": 90, "notify": "batch"}
        r = Result(
            uid=u.id,
            name="alpha",
            score=80,
            category="Словарный",
            status="free",
            mode="mt",
            evidence="test",
            checked=time.time(),
        )
        s.add(r)
        await s.flush()
        enqueue(s, u, r, "🟢 Свободен", "found")
        assert await count(s, Notice) == 0
        r.score = 95
        enqueue(s, u, r, "🟢 Свободен", "found")
        enqueue(s, u, r, "🔴 Занят → 🟢 Свободен", "change")
        for n in (await s.scalars(select(Notice))).all():
            n.due = 0
    api = SimpleNamespace(send_message=AsyncMock())
    assert await deliver(db, api)
    assert "Подборка" in api.send_message.await_args.args[1]
    async with db.tx() as s:
        u = await user(s, 44)
        u.prefs = {"notify": "off"}
        r = await s.scalar(select(Result))
        enqueue(s, u, r, "🟢 Свободен", "found")
        enqueue(s, u, r, "🟢 Свободен", "manual")
        assert await count(s, Notice) == 1
    assert await deliver(db, api)
    assert "Повторная проверка" in api.send_message.await_args.args[1]
