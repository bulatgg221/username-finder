import json
import re

from sqlalchemy import delete, select, update

from bot.handlers.screens import owned
from bot.states.inputs import HINTS, RETURNS
from core.checker import STATUS
from core.filters import ALGORITHMS, FEATURES, SOURCES, Filters
from core.lexicon import THEMES, builtin, translit, words
from core.scheduler import start_job
from database.models import History, Profile, Recheck, Result, Watch
from database.repository import (
    LIMITS,
    count,
    latest,
    prefs,
    set_value,
    setting,
    stop_for,
    user,
)
from services.exporter import SORT
from services.monitoring import add_watch, normalize

ADMIN_FIELDS = {"limits", "ban", "unban", "shared"}


def change(u, **changes):
    u.filters = Filters(**{**u.filters, **changes}).model_dump()


def preference(u, **changes):
    u.prefs = {**u.prefs, **changes}


def owner_only(u, app):
    if u.id != app.owner:
        raise ValueError("Доступно только владельцу.")


def number(v, low, high):
    if not re.fullmatch(r"[0-9]{1,19}", v) or not low <= int(v) <= high:
        raise ValueError(f"Введите целое число от {low} до {high}.")
    return int(v)


def profile_data(u):
    return {"version": 1, "filters": Filters(**u.filters).model_dump(), "lex": u.lex}


def verify_profile(data):
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("filters"), dict)
    ):
        raise ValueError("Нужен JSON-профиль Username Finder версии 1.")
    lex = data.get("lex", {})
    if not isinstance(lex, dict) or set(lex) - {"custom", "categories"}:
        raise ValueError("Некорректные словари профиля.")
    custom = lex.get("custom", [])
    cats = lex.get("categories", {})
    if not isinstance(custom, list) or not isinstance(cats, dict) or len(cats) > 15:
        raise ValueError("Недопустимый размер словаря.")

    def clean(items, limit):
        if not isinstance(items, list) or not all(isinstance(x, str) and len(x) <= 32 for x in items):
            raise ValueError("Некорректные слова.")
        return words(" ".join(items), limit)

    lex = {
        "custom": clean(custom, 3000),
        "categories": {title(k): clean(v, 120) for k, v in cats.items()},
    }
    if set(lex["categories"]) & THEMES.keys():
        raise ValueError("Название зарезервировано.")
    f = Filters(**data["filters"])
    if f.theme and f.theme not in {**THEMES, **lex["categories"]}:
        raise ValueError("В профиле отсутствует категория.")
    return {"version": 1, "filters": f.model_dump(), "lex": lex}


def title(text):
    if not isinstance(text, str) or not re.fullmatch(r"[\w .+\-]{1,32}", text.strip()):
        raise ValueError("Название: 1–32 буквы, цифры, пробел, +, - или точка.")
    return text.strip()


async def save_profile(s, u, name, data, existing=None):
    name = title(name)
    other = await s.scalar(select(Profile).where(Profile.uid == u.id, Profile.title == name))
    if other and other != existing:
        raise ValueError("Профиль с таким именем уже есть.")
    if existing:
        existing.title = name
    else:
        if await count(s, Profile, Profile.uid == u.id) >= 100:
            raise ValueError("Достигнут предел в 100 профилей.")
        existing = Profile(uid=u.id, title=name, config=data)
        s.add(existing)
    await s.flush()
    return existing


async def accept(s, u, app, text):
    parts = u.prompt.split(":")
    field = parts[0]
    if field not in HINTS:
        return "home", "Выберите раздел меню."
    if field in ADMIN_FIELDS:
        owner_only(u, app)
    val = text.strip()
    dest = RETURNS.get(field, "filters")
    note = "Сохранено."
    if field == "length":
        ns = re.split(r"\s*[-–—:.]+\s*|\s+", val)
        if len(ns) not in (1, 2):
            raise ValueError("Пример диапазона: 5–8.")
        change(u, low=number(ns[0], 1, 32), high=number(ns[-1], 1, 32))
    elif field in ("must", "exclude"):
        change(u, **{field: words(val, 12 if field == "must" else 60)})
    elif field in ("prefix", "suffix", "synonym"):
        token = translit(val)
        if field == "synonym" and token and token not in builtin()[3]:
            raise ValueError("В словаре нет этой группы. Попробуйте dark, frost, light, game или moon.")
        change(u, **{field: token})
    elif field in ("mask", "pattern"):
        change(u, mask=val if field == "mask" else "", pattern=val if field == "pattern" else "")
    elif field == "score":
        change(u, score=number(val, 0, 100))
    elif field == "target":
        change(u, target=number(val, 1, (await setting(s, "limits", LIMITS))["target"]))
    elif field == "category":
        if "=" not in val:
            raise ValueError("Формат: Название = слово слово.")
        k, v = val.split("=", 1)
        k = title(k)
        cats = dict(u.lex.get("categories", {}))
        if k in THEMES or k in THEMES.values():
            raise ValueError("Выберите своё название.")
        if k not in cats and len(cats) >= 15:
            raise ValueError("Предел: 15 своих категорий.")
        group = words(v, 120)
        if not group:
            raise ValueError("Добавьте хотя бы одно слово.")
        cats[k] = group
        u.lex = {**u.lex, "categories": cats}
        change(u, theme=k)
    elif field in ("dict", "shared"):
        current = u.lex.get("custom", []) if field == "dict" else await setting(s, "dictionary", [])
        updated = list(dict.fromkeys(current + words(val)))
        if len(updated) > 3000:
            raise ValueError("В одном словаре допускается до 3000 слов.")
        if field == "dict":
            u.lex = {**u.lex, "custom": updated}
        else:
            await set_value(s, "dictionary", updated)
        note = f"Добавлено слов: {len(updated) - len(current)}. Всего: {len(updated)}."
    elif field in ("watch", "watchfile"):
        items = [normalize(n) for n in val.replace(",", " ").split()]
        if not items:
            raise ValueError("Добавьте хотя бы одно имя.")
        n = await add_watch(s, u, items)
        note = f"Добавлено в мониторинг: {n}. Повторы пропущены."
    elif field == "query":
        q = val.lower().removeprefix("@")
        if not re.fullmatch("[a-z0-9_]{0,32}", q):
            raise ValueError("Введите часть имени латиницей.")
        preference(u, query=q)
    elif field in ("profile", "rename", "duplicate", "profilefile"):
        rec = None
        if field == "profilefile":
            try:
                imported = json.loads(val)
            except (json.JSONDecodeError, RecursionError):
                raise ValueError("Файл содержит некорректный JSON.") from None
            data = verify_profile(imported)
            name = title(imported.get("title", "Импорт"))
        elif field == "profile":
            data, name = profile_data(u), val
        else:
            rec = await owned(s, Profile, u.id, parts[1])
            data, name = rec.config, val
        r = await save_profile(s, u, name, data, rec if field == "rename" else None)
        dest = "profile:" + str(r.id)
    elif field == "threshold":
        preference(u, threshold=number(val, 0, 100))
    elif field == "interval":
        interval = number(val, 1, 10080) * 60
        preference(u, interval=interval)
        minimum = (await setting(s, "limits", LIMITS))["interval"]
        await s.execute(
            update(Watch)
            .where(Watch.uid == u.id, Watch.checked_at > 0)
            .values(due=Watch.checked_at + max(interval, minimum))
        )
    elif field in ("ban", "unban"):
        uid = number(val, 1, 2**63 - 1)
        if uid == app.owner:
            raise ValueError("Это ID владельца.")
        target = await user(s, uid)
        target.banned = field == "ban"
        if target.banned:
            await stop_for(s, uid, True)
    elif field == "limits":
        raw = val.split()
        if len(raw) != 4:
            raise ValueError("Введите четыре числа.")
        gap, target, watch, mins = [
            number(v, *bounds) for v, bounds in zip(raw, [(2, 3600), (1, 10000), (1, 5000), (1, 10080)])
        ]
        await set_value(s, "limits", dict(gap=gap, target=target, watch=watch, interval=mins * 60))
    u.prompt = ""
    return dest, note


async def act(s, u, app, data):
    parts = data.split(":")
    k = parts[0]
    args = parts[1:]
    f = Filters(**u.filters)
    p = prefs(u)
    note = ""
    if k == "ask":
        field = args[0]
        if field not in HINTS:
            raise ValueError("Неизвестное поле.")
        if field in ADMIN_FIELDS:
            owner_only(u, app)
        u.prompt = ":".join(args)
        return "input", ""
    if k == "clearinput":
        if u.prompt not in (
            "must",
            "exclude",
            "prefix",
            "suffix",
            "mask",
            "pattern",
            "query",
            "synonym",
        ):
            raise ValueError("Откройте поле заново.")
        return await accept(s, u, app, "")
    u.prompt = ""
    if (
        k in ("admin", "errors", "monitoron", "backup")
        or k in ("do", "confirm")
        and args[0] in ("stopall", "cleardict")
    ):
        owner_only(u, app)
    if k == "start":
        await start_job(s, u)
        return "progress", ""
    if k in ("pause", "resume", "stop"):
        j = await latest(s, u.id)
        if j and j.state in ("run", "pause"):
            j.state = {"pause": "pause", "resume": "run", "stop": "stop"}[k]
        return "progress", ""
    if k == "len":
        if args[0] == "all":
            change(u, low=1 if f.collectible else 5, high=32, mask="", pattern="")
        else:
            change(u, low=int(args[0]), high=int(args[0]), mask="", pattern="")
        return "filters", ""
    if k == "flag":
        key = args[0]
        if key not in ("collectible", "digits", "underscore", "clean"):
            raise ValueError("Неизвестное поле.")
        updates = {key: not getattr(f, key)}
        if key == "collectible":
            updates.update(
                low=5 if f.collectible else 1, high=8 if f.collectible else 4, mask="", pattern=""
            )
        change(u, **updates)
        return "filters", ""
    if k == "list":
        key, item = args
        allowed = {"features": FEATURES, "sources": SOURCES, "algorithms": ALGORITHMS}
        if key not in allowed or item not in allowed[key]:
            raise ValueError("Недопустимая настройка.")
        selected = list(getattr(f, key))
        if item in selected:
            selected.remove(item)
        else:
            selected.append(item)
        extra = {}
        if key == "features" and item in selected:
            if item in ("alnum", "digits"):
                extra["digits"] = True
            if item == "under":
                extra["underscore"] = True
        change(u, **{key: selected, **extra})
        return key, ""
    if k == "theme":
        options = ["", *THEMES, *u.lex.get("categories", {})]
        change(u, theme=options[int(args[0])])
        return "themes", ""
    if k == "order":
        if args[0] not in SORT or args[1] not in ("favorites", "results"):
            raise ValueError("Неизвестная сортировка.")
        preference(u, sort=args[0])
        return args[1], ""
    if k == "status":
        if args[0] not in {"all", *STATUS}:
            raise ValueError("Неизвестный статус.")
        preference(u, status=args[0])
        return "results", ""
    if k in ("star", "again", "follow"):
        r = await owned(s, Result, u.id, args[0])
        if k == "star":
            r.fav = not r.fav
        elif k == "follow":
            note = f"Добавлено в мониторинг: {await add_watch(s, u, [r.name])}."
        else:
            existing = await s.scalar(select(Recheck).where(Recheck.uid == u.id, Recheck.name == r.name))
            if not existing:
                s.add(Recheck(uid=u.id, name=r.name, mode=p["mode"]))
            note = "Перепроверка в очереди. Ответ придёт в этот чат."
        dest = u.screen if u.screen.startswith(f"card:{r.id}:") else f"card:{r.id}"
        return dest, note
    if k == "apply":
        r = await owned(s, Profile, u.id, args[0])
        verified = verify_profile(r.config)
        u.filters, u.lex = verified["filters"], verified["lex"]
        return "filters", "Профиль применён."
    if k == "do":
        action = args[0]
        if action == "unwatch":
            r = await owned(s, Watch, u.id, args[1])
            await s.execute(delete(History).where(History.watch == r.id))
            await s.delete(r)
            return "watches", "Имя удалено."
        if action in ("replace", "delprofile"):
            r = await owned(s, Profile, u.id, args[1])
            if action == "replace":
                r.config = profile_data(u)
            else:
                await s.delete(r)
            return "profiles", "Готово."
        if action == "stopall":
            await stop_for(s)
        elif action == "cleardict":
            await set_value(s, "dictionary", [])
        else:
            raise ValueError("Неизвестное действие.")
        return "admin", "Готово."
    if k == "usemode":
        mode = args[0]
        if mode not in ("bot", "mt"):
            raise ValueError("Неизвестный режим.")
        if mode == "mt" and not app.checker.mt:
            raise ValueError("Владелец должен подключить MTProto в мастере настройки.")
        if mode != p["mode"]:
            preference(u, mode=mode)
            await s.execute(
                update(Watch).where(Watch.uid == u.id).values(mode=mode, last="", checked_at=0, due=0)
            )
        return "settings", ""
    if k == "notify":
        if args[0] not in ("single", "batch", "off"):
            raise ValueError("Неизвестный режим.")
        preference(u, notify=args[0])
        return "settings", ""
    if k == "monitoron":
        await set_value(s, "monitor_on", True)
        return "admin", "Мониторинг включён."
    return data, ""
