import csv
import json
from datetime import datetime, timezone

from sqlalchemy import func, select

from core.checker import MODES, STATUS
from database.models import Result

SORT = {
    "score": ("Редкость", Result.score.desc()),
    "length": ("Длина", func.length(Result.name)),
    "date": ("Дата находки", Result.first.desc()),
    "category": ("Категория", Result.category),
    "status": ("Доступность", Result.status),
    "name": ("Имя", Result.name),
}


def query(uid, p, fav=False):
    q = select(Result).where(Result.uid == uid)
    if fav:
        q = q.where(Result.fav.is_(True))
    else:
        if p["status"] != "all":
            q = q.where(Result.status == p["status"])
        if p["query"]:
            q = q.where(Result.name.contains(p["query"], autoescape=True))
    return q.order_by(SORT[p["sort"]][1], Result.id)


def stamp(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


async def export(db, uid, p, fmt, path, fav=False):
    fields = [
        "username",
        "length",
        "rarity",
        "category",
        "status",
        "source",
        "evidence",
        "discovered_utc",
        "checked_utc",
        "favorite",
    ]
    total = 0
    with open(path, "w", encoding="utf-8-sig" if fmt == "csv" else "utf-8", newline="") as out:
        if fmt == "json":
            out.write("[")
        if fmt == "csv":
            writer = csv.DictWriter(out, fieldnames=fields)
            writer.writeheader()
        async with db.session() as s:
            rows = await s.stream_scalars(query(uid, p, fav).execution_options(yield_per=128))
            async for r in rows:
                data = dict(
                    zip(
                        fields,
                        [
                            "@" + r.name,
                            len(r.name),
                            r.score,
                            r.category,
                            STATUS[r.status],
                            MODES[r.mode],
                            r.evidence,
                            stamp(r.first),
                            stamp(r.checked),
                            r.fav,
                        ],
                    )
                )
                if fmt == "csv":
                    writer.writerow(data)
                elif fmt == "txt":
                    out.write(data["username"] + "\n")
                elif fmt == "json":
                    if total:
                        out.write(",\n")
                    out.write(json.dumps(data, ensure_ascii=False))
                total += 1
        if fmt == "json":
            out.write("]\n")
    return total
