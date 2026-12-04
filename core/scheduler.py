import asyncio
import secrets
import time
from dataclasses import dataclass

from sqlalchemy import case, select

from core.checker import STATUS
from core.filters import Filters
from core.generator import Generator
from core.lexicon import Lexicon
from core.queue import WakeQueue
from core.rarity import rarity
from database.models import Job, Recheck, Result, Seen, User, Watch
from database.repository import (
    LIMITS,
    latest,
    lexdata,
    prefs,
    record_error,
    result_for,
    setting,
)
from services.monitoring import transition
from services.notifications import enqueue


async def start_job(s, u):
    j = await latest(s, u.id)
    if j and j.state in ("run", "pause"):
        return j
    f = Filters.model_validate(u.filters)
    limit = (await setting(s, "limits", LIMITS))["target"]
    if f.target > limit:
        raise ValueError(f"Лимит задачи: {limit}. Измените объём в генераторе.")
    forced = "".join([f.prefix, f.suffix, *f.must, f.mask])
    features = set(f.features)
    if not f.digits and (
        any(c.isdigit() for c in forced) or "D" in f.mask or features & {"digits", "alnum"}
    ):
        raise ValueError("Включите цифры в фильтрах или измените условие.")
    if not f.underscore and ("_" in forced or "under" in features):
        raise ValueError("Включите подчёркивания в фильтрах или измените условие.")
    if "letters" in features and features & {"alnum", "digits", "under"}:
        raise ValueError("«Только буквы» несовместимо с требованием цифр или подчёркивания.")
    if any(w in token for token in [f.prefix, f.suffix, *f.must] for w in f.exclude):
        raise ValueError("Исключённый фрагмент входит в обязательное условие.")
    data = await lexdata(s, u)
    if f.theme and f.theme not in Lexicon(**data).themes:
        raise ValueError("Выбранная категория больше не существует.")
    if f.synonym and not Lexicon(**data).synonyms.get(f.synonym):
        raise ValueError("Синонимов для этого слова нет в локальном словаре.")
    j = Job(uid=u.id, config=f.model_dump(), lex=data, seed=secrets.randbits(31), mode=prefs(u)["mode"])
    s.add(j)
    await s.flush()
    return j


@dataclass
class Work:
    model: type
    id: int
    uid: int
    name: str
    mode: str
    score: int
    category: str


class Scheduler:
    def __init__(self, db, checker):
        self.db, self.checker = db, checker
        self.signal = WakeQueue()
        self.turn = 0
        self.last = {Job: 0, Watch: 0, Recheck: 0}

    async def reserve(self, model):
        async with self.db.tx() as s:
            now = time.time()
            if model is Watch and not await setting(s, "monitor_on", True):
                return
            stmt = (
                select(model)
                .join(User, User.id == model.uid)
                .where(User.banned.is_(False), model.due <= now)
            )
            if model is Job:
                stmt = stmt.where(Job.state == "run")
            stmt = stmt.order_by(case((model.id > self.last[model], 0), else_=1), model.id).limit(1)
            row = await s.scalar(stmt)
            if not row:
                return
            self.last[model] = row.id
            if model is Job:
                if not row.pending:
                    f = Filters.model_validate(row.config)
                    gen = Generator(f, Lexicon(**row.lex), row.seed)
                    max_attempts = max(3000, f.target * 120)
                    end = min(gen.bounds if gen.bounds is not None else max_attempts, max_attempts)
                    batch = {}
                    for i in range(row.cursor, min(row.cursor + 96, end)):
                        name = gen.make(i)
                        rating = gen.evaluate(name)
                        if rating:
                            batch.setdefault(name, (i, rating))
                    used = (
                        set(
                            (
                                await s.scalars(
                                    select(Seen.name).where(Seen.job == row.id, Seen.name.in_(batch))
                                )
                            ).all()
                        )
                        if batch
                        else set()
                    )
                    for name, (index, (score, category)) in batch.items():
                        if name not in used:
                            row.cursor = index + 1
                            row.pending, row.score, row.category = name, score, category
                            row.generated += 1
                            s.add(Seen(job=row.id, name=name))
                            break
                    else:
                        row.cursor = min(row.cursor + 96, end)
                        if row.cursor >= end:
                            row.state = "done"
                            row.note = (
                                "Перебор завершён"
                                if gen.bounds is not None and end == gen.bounds
                                else "Достигнут бюджет перебора. Расширьте фильтры."
                            )
                        else:
                            row.due = now + 0.05
                        return True
                return Work(model, row.id, row.uid, row.pending, row.mode, row.score, row.category)
            u = await s.get(User, row.uid)
            lex = Lexicon(**await lexdata(s, u))
            old = await result_for(s, row.uid, row.name)
            return Work(
                model,
                row.id,
                row.uid,
                row.name,
                row.mode,
                old.score if old else rarity(row.name, lex),
                old.category if old else ("Словарный" if row.name in lex.known else "Из списка"),
            )

    async def finish(self, work, v):
        async with self.db.tx() as s:
            row = await s.get(work.model, work.id)
            if not row:
                return
            u = await s.get(User, work.uid)
            if u.banned or (work.model is Job and row.state not in ("run", "pause")):
                return
            if work.model is Job and row.pending != work.name:
                return
            if work.model is Watch and (
                row.mode != work.mode or not await setting(s, "monitor_on", True)
            ):
                return
            if v.status == "wait":
                row.due = v.retry
                if work.model is Job:
                    row.note = v.reason
                return
            r = await result_for(s, work.uid, work.name)
            previous = r.status if r else None
            if not r:
                r = Result(uid=work.uid, name=work.name)
                s.add(r)
            r.status, r.evidence, r.checked, r.mode = v.status, v.reason, v.at, work.mode
            r.score, r.category = work.score, work.category
            await s.flush()
            if work.model is Job:
                row.pending = ""
                row.checked += 1
                row.counts = {**row.counts, v.status: row.counts.get(v.status, 0) + 1}
                row.note = ""
                row.due = time.time() + 0.1
                if row.checked >= row.config["target"]:
                    row.state = "done"
                interesting = v.status == "free" or (row.config["collectible"] and v.status == "collect")
                if interesting and previous != v.status:
                    enqueue(s, u, r, STATUS[v.status], "found")
            elif work.model is Watch:
                old = transition(s, row, v.status, v.at)
                if old:
                    enqueue(s, u, r, STATUS[old] + " → " + STATUS[v.status], "change")
                limits = await setting(s, "limits", LIMITS)
                row.due = time.time() + max(limits["interval"], prefs(u)["interval"])
            else:
                enqueue(s, u, r, STATUS[v.status], "manual")
                await s.delete(row)

    async def step(self):
        models = (Job, Watch, Recheck)
        for _ in models:
            model = models[self.turn % 3]
            self.turn += 1
            work = await self.reserve(model)
            if work is True:
                return True
            if not work:
                continue
            v = await self.checker.check(work.name, work.mode, fresh=model is not Job)
            await self.finish(work, v)
            return True
        return False

    async def run(self):
        while True:
            try:
                if await self.step():
                    await asyncio.sleep(0.02)
                else:
                    await self.signal.wait()
            except Exception as e:
                await record_error(self.db, "Очередь", e)
                await asyncio.sleep(5)
