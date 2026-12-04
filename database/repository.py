import asyncio
import sqlite3
from contextlib import asynccontextmanager

from sqlalchemy import delete, event, func, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .models import Base, Incident, Job, Notice, Recheck, Result, Setting, User

LIMITS = {"gap": 8, "target": 500, "watch": 100, "interval": 3600}


class Store:
    def __init__(self, path):
        self.path = path
        self.engine = create_async_engine(URL.create("sqlite+aiosqlite", database=str(path)))

        @event.listens_for(self.engine.sync_engine, "connect")
        def configure(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA busy_timeout=10000")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        self.session = async_sessionmaker(self.engine, expire_on_commit=False)
        self.lock = asyncio.Lock()

    async def open(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    @asynccontextmanager
    async def tx(self):
        async with self.lock:
            async with self.session.begin() as s:
                yield s

    async def backup(self, path):
        def copy():
            with sqlite3.connect(self.path) as src, sqlite3.connect(path) as dst:
                src.backup(dst)

        await asyncio.to_thread(copy)


async def user(s, uid):
    u = await s.get(User, uid)
    if u is None:
        u = User(id=uid)
        s.add(u)
        await s.flush()
    return u


async def setting(s, key, default):
    obj = await s.get(Setting, key)
    return obj.value if obj else default


async def set_value(s, key, value):
    obj = await s.get(Setting, key)
    if obj:
        obj.value = value
    else:
        s.add(Setting(key=key, value=value))


async def latest(s, uid):
    return await s.scalar(select(Job).where(Job.uid == uid).order_by(Job.id.desc()).limit(1))


async def count(s, model, *conditions):
    return await s.scalar(select(func.count()).select_from(model).where(*conditions))


async def stop_for(s, uid=None, block=False):
    from sqlalchemy import update

    jobs = update(Job).where(Job.state.in_(["run", "pause"]))
    if uid is not None:
        jobs = jobs.where(Job.uid == uid)
    await s.execute(jobs.values(state="stop", note="Остановлено администратором"))
    for model in (Recheck, Notice):
        stmt = delete(model)
        await s.execute(stmt.where(model.uid == uid) if uid is not None else stmt)
    if block or uid is None:
        # Global monitor suspension is reversible and retains lists/history.
        if uid is None:
            await set_value(s, "monitor_on", False)


async def record_error(db, where, exc):
    async with db.tx() as s:
        s.add(Incident(message=f"{where} · {type(exc).__name__}"))
        last = await s.scalar(select(func.max(Incident.id)))
        if last and last > 300:
            await s.execute(delete(Incident).where(Incident.id < last - 300))


def prefs(u):
    return {
        "mode": "bot",
        "notify": "single",
        "threshold": 0,
        "sort": "score",
        "status": "all",
        "query": "",
        "interval": 3600,
        **u.prefs,
    }


async def lexdata(s, u):
    return {**u.lex, "global_words": await setting(s, "dictionary", [])}


async def result_for(s, uid, name):
    return await s.scalar(select(Result).where(Result.uid == uid, Result.name == name))
