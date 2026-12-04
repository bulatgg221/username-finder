import time

from sqlalchemy import JSON, BigInteger, Boolean, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped
from sqlalchemy.orm import mapped_column as col


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = col(BigInteger, primary_key=True, autoincrement=False)
    filters: Mapped[dict] = col(JSON, default=dict)
    prefs: Mapped[dict] = col(JSON, default=dict)
    lex: Mapped[dict] = col(JSON, default=dict)
    banned: Mapped[bool] = col(Boolean, default=False)
    panel: Mapped[int] = col(default=0)
    screen: Mapped[str] = col(default="home")
    prompt: Mapped[str] = col(default="")


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    config: Mapped[dict] = col(JSON)
    lex: Mapped[dict] = col(JSON)
    mode: Mapped[str] = col()
    seed: Mapped[int] = col()
    state: Mapped[str] = col(default="run", index=True)
    cursor: Mapped[int] = col(default=0)
    generated: Mapped[int] = col(default=0)
    checked: Mapped[int] = col(default=0)
    counts: Mapped[dict] = col(JSON, default=dict)
    started: Mapped[float] = col(default=time.time)
    due: Mapped[float] = col(default=0.0, index=True)
    pending: Mapped[str] = col(default="")
    score: Mapped[int] = col(default=0)
    category: Mapped[str] = col(default="")
    note: Mapped[str] = col(default="")


class Seen(Base):
    __tablename__ = "job_names"
    job: Mapped[int] = col(primary_key=True)
    name: Mapped[str] = col(primary_key=True)


class Result(Base):
    __tablename__ = "results"
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    name: Mapped[str] = col()
    score: Mapped[int] = col()
    category: Mapped[str] = col()
    status: Mapped[str] = col()
    evidence: Mapped[str] = col()
    mode: Mapped[str] = col()
    first: Mapped[float] = col(default=time.time)
    checked: Mapped[float] = col()
    fav: Mapped[bool] = col(default=False)
    __table_args__ = (UniqueConstraint("uid", "name"), {"sqlite_autoincrement": True})


class Watch(Base):
    __tablename__ = "watches"
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    name: Mapped[str] = col()
    mode: Mapped[str] = col()
    due: Mapped[float] = col(default=0.0, index=True)
    last: Mapped[str] = col(default="")
    checked_at: Mapped[float] = col(default=0.0)
    __table_args__ = (UniqueConstraint("uid", "name"), {"sqlite_autoincrement": True})


class History(Base):
    __tablename__ = "watch_history"
    id: Mapped[int] = col(primary_key=True)
    watch: Mapped[int] = col(index=True)
    at: Mapped[float] = col(default=time.time)
    old: Mapped[str] = col()
    new: Mapped[str] = col()


class Recheck(Base):
    __tablename__ = "rechecks"
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    name: Mapped[str] = col()
    mode: Mapped[str] = col()
    due: Mapped[float] = col(default=0.0, index=True)
    __table_args__ = (UniqueConstraint("uid", "name"), {"sqlite_autoincrement": True})


class Cache(Base):
    __tablename__ = "cache"
    scope: Mapped[str] = col(primary_key=True)
    name: Mapped[str] = col(primary_key=True)
    status: Mapped[str] = col()
    reason: Mapped[str] = col()
    checked: Mapped[float] = col()


class Profile(Base):
    __tablename__ = "profiles"
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    title: Mapped[str] = col()
    config: Mapped[dict] = col(JSON)
    __table_args__ = (UniqueConstraint("uid", "title"), {"sqlite_autoincrement": True})


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = col(primary_key=True)
    value: Mapped[dict] = col(JSON)


class Notice(Base):
    __tablename__ = "notices"
    __table_args__ = {"sqlite_autoincrement": True}
    observed: Mapped[float] = col(default=time.time)
    id: Mapped[int] = col(primary_key=True)
    uid: Mapped[int] = col(BigInteger, index=True)
    name: Mapped[str] = col()
    label: Mapped[str] = col()
    score: Mapped[int] = col()
    category: Mapped[str] = col()
    kind: Mapped[str] = col()
    due: Mapped[float] = col(index=True)
    rid: Mapped[int] = col()


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = col(primary_key=True)
    at: Mapped[float] = col(default=time.time)
    message: Mapped[str] = col()
