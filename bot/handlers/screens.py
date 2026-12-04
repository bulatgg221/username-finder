import time
from datetime import datetime, timezone

from sqlalchemy import func, select

from bot.keyboards.inline import HOME, grid, pages
from bot.states.inputs import HINTS, RETURNS
from core.checker import MODES, STATUS
from core.filters import ALGORITHMS, FEATURES, SOURCES, Filters
from core.generator import Generator
from core.lexicon import THEMES, Lexicon
from database.models import (
    History,
    Incident,
    Job,
    Profile,
    Result,
    User,
    Watch,
)
from database.repository import LIMITS, count, latest, lexdata, prefs, setting
from services.exporter import SORT, query

STATE = {"run": "Выполняется", "pause": "На паузе", "done": "Завершён", "stop": "Остановлен"}
NOTIFY = {"single": "По одному", "batch": "Подборками", "off": "Отключены"}
LABELS = {
    "must": "Обязательные слова",
    "exclude": "Исключить",
    "prefix": "Начинается на",
    "suffix": "Заканчивается на",
    "mask": "Маска",
    "pattern": "Шаблон повторов",
    "synonym": "Синонимы",
    "score": "Мин. рейтинг",
}


def date(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d.%m %H:%M UTC")


def summary(f):
    types = ", ".join(FEATURES[k] for k in f.features) or (
        "буквы" if not f.digits and not f.underscore else "смешанные символы"
    )
    return f"{f.low}–{f.high} симв. · {types} · от {f.score}/100"


def mark(on):
    return "✓ " if on else "▫ "


def clipped(value, limit=72):
    text = ", ".join(value) if isinstance(value, list) else str(value)
    return (text[: limit - 1] + "…") if len(text) > limit else text


def getpage(parts):
    return min(10**6, max(0, int(parts[1]))) if len(parts) > 1 else 0


async def owned(s, model, uid, id_):
    obj = await s.get(model, int(id_))
    if obj is None or obj.uid != uid:
        raise ValueError("Запись уже удалена или недоступна.")
    return obj


async def render(s, u, where, app):
    parts = where.split(":")
    key = parts[0]
    f = Filters.model_validate(u.filters)
    p = prefs(u)
    if key == "input":
        field = u.prompt.split(":")[0]
        if field not in HINTS:
            return await render(s, u, "home", app)
        clear = field in ("must", "exclude", "prefix", "suffix", "mask", "pattern", "query", "synonym")
        return "✎ Ввод\n\n" + HINTS[field], ([[("Очистить поле", "clearinput")]] if clear else []) + [
            [("‹ Отмена", RETURNS.get(field, "filters"))]
        ]
    if key in ("home", "progress"):
        j = await latest(s, u.id)
        status = STATE[j.state] if j else "Ожидание запуска"
        if key == "home":
            return (
                f"Username Finder\nПоиск редких юзернеймов Telegram\n\nСтатус: {status}\n"
                f"Проверено: {j.checked if j else 0} · Свободных: {j.counts.get('free', 0) if j else 0}\n"
                f"Режим: {MODES[p['mode']]}",
                [
                    [
                        (
                            "🔎 "
                            + ("Мой поиск" if j and j.state in ("run", "pause") else "Начать поиск"),
                            "start",
                        )
                    ]
                ]
                + grid(
                    [
                        ("⚙️ Фильтры", "filters"),
                        ("🧬 Генератор", "generator"),
                        ("📡 Мониторинг", "watches"),
                        ("⭐ Избранное", "favorites"),
                        ("📊 Статистика", "stats"),
                        ("📂 Результаты", "results"),
                        ("📥 Импорт", "imports"),
                        ("📤 Экспорт", "exports"),
                        ("🛠 Настройки", "settings"),
                        ("❔ Помощь", "help"),
                    ]
                ),
            )
        if not j:
            return "Поиск ещё не запускался.", [[("🔎 Начать", "start")], [HOME]]
        target = j.config["target"]
        elapsed = int(time.time() - j.started)
        text = (
            f"🔎 Поиск №{j.id} · {STATE[j.state]}\n{j.checked / target:.1%} · {j.checked} из {target}\n"
            f"С момента запуска: {elapsed // 3600:02}:{elapsed // 60 % 60:02}:{elapsed % 60:02}\n\n"
            f"Сгенерировано уникальных: {j.generated}\nПроверено: {j.checked}\n"
            + "\n".join(f"{label}: {j.counts.get(k, 0)}" for k, label in STATUS.items() if k != "wait")
            + f"\n\n{summary(Filters(**j.config))}\n{MODES[j.mode]}"
        )
        if j.note:
            text += (
                "\n"
                + j.note
                + (f" · до {date(j.due)}" if j.state == "run" and j.due > time.time() else "")
            )
        controls = (
            [("⏸ Пауза", "pause"), ("⏹ Стоп", "stop")]
            if j.state == "run"
            else [("▶ Продолжить", "resume"), ("⏹ Стоп", "stop")]
            if j.state == "pause"
            else [("🔎 Новый поиск", "start")]
        )
        target_view = (
            ("💎 Коллекционные", "status:collect")
            if j.config["collectible"]
            else ("🟢 Свободные", "status:free")
        )
        return text, [
            controls,
            [("🔄 Обновить", "progress"), ("📂 Результаты", "results")],
            [target_view, HOME],
        ]
    if key == "filters":
        text = (
            "⚙️ Фильтры поиска\n\n"
            + summary(f)
            + "\nЛатинские буквы разрешены всегда.\nТематика: "
            + THEMES.get(f.theme, f.theme or "Все категории")
        )
        rows = [
            [
                ("↔ Длина · " + str(f.low) + "–" + str(f.high), "length"),
                ("💎 " + mark(f.collectible) + "Коллекционные", "flag:collectible"),
            ],
            [
                (mark(f.digits) + "Цифры", "flag:digits"),
                (mark(f.underscore) + "Символ _", "flag:underscore"),
            ],
            [("Типы имени · " + str(len(f.features)), "features"), ("Тематика", "themes")],
            [(mark(f.clean) + "Отсеивать трудночитаемые", "flag:clean")],
        ]
        for k, label in LABELS.items():
            v = getattr(f, k)
            if v:
                text += f"\n{label}: {clipped(v)}"
        rows += grid([(v, "ask:" + k) for k, v in LABELS.items()])
        rows += [[("🗂 Мои профили", "profiles"), ("📋 Копия настроек", "copycfg")], [HOME]]
        return text, rows
    if key == "length":
        return "↔ Длина имени\n\nВыберите точную длину или введите границы.", grid(
            [(str(i), "len:" + str(i)) for i in range(5, 11)], 3
        ) + [
            [("Произвольная / диапазон", "ask:length"), ("Весь диапазон", "len:all")],
            [("‹ Фильтры", "filters")],
        ]
    if key in ("features", "algorithms", "sources"):
        items = {"features": FEATURES, "algorithms": ALGORITHMS, "sources": SOURCES}[key]
        selected = getattr(f, key)
        return {
            "features": "Типы имени · выбранные условия действуют вместе",
            "algorithms": "Алгоритмы · чередуются при генерации",
            "sources": "Источники слов",
        }[key], grid([(mark(k in selected) + v, f"list:{key}:{k}") for k, v in items.items()]) + [
            [("‹ Назад", "filters" if key == "features" else "generator")]
        ]
    if key == "themes":
        themes = list(THEMES.items()) + [(k, k) for k in u.lex.get("categories", {})]
        return "Тематика · основа имени содержит слово категории", [
            [("Все категории", "theme:0")]
        ] + grid([(mark(f.theme == k) + v, f"theme:{i}") for i, (k, v) in enumerate(themes, 1)]) + [
            [("＋ Своя категория", "ask:category"), ("‹ Фильтры", "filters")]
        ]
    if key == "generator":
        return (
            "🧬 Генератор\n\n"
            + summary(f)
            + "\nАлгоритмы: "
            + ", ".join(ALGORITHMS[a] for a in f.algorithms)
            + f"\nЦель: {f.target} имён",
            [
                [("Алгоритмы", "algorithms"), ("Источники слов", "sources")],
                [("Объём поиска", "ask:target"), ("Мой словарь", "ask:dict")],
                [("👁 Предпросмотр", "preview"), ("🔎 Начать", "start")],
                [HOME],
            ],
        )
    if key == "preview":
        import secrets

        g = Generator(f, Lexicon(**await lexdata(s, u)), secrets.randbits(30))
        out = {}
        for i in range(min(800, g.bounds if g.bounds is not None else 800)):
            n = g.make(i)
            if n not in out and (rating := g.evaluate(n)):
                out[n] = rating[0]
            if len(out) >= 8:
                break
        return "👁 Кандидаты до проверки\n\n" + (
            "\n".join(f"@{n} · {v}/100" for n, v in out.items()) or "Нет совпадений. Расширьте фильтры."
        ), [[("Ещё варианты", "preview"), ("‹ Генератор", "generator")], [HOME]]
    if key in ("results", "favorites"):
        page = getpage(parts)
        fav = key == "favorites"
        rows = (await s.scalars(query(u.id, p, fav).offset(page * 8).limit(9))).all()
        title = "⭐ Избранное" if fav else "📂 Результаты"
        title += "\nСортировка: " + SORT[p["sort"]][0]
        if not fav:
            title += (
                "\nСтатус: "
                + STATUS.get(p["status"], "Все")
                + (f" · запрос «{p['query']}»" if p["query"] else "")
            )
        buttons = [
            [(f"{STATUS[r.status].split()[0]} @{r.name} · {r.score}/100", f"card:{r.id}:{key}:{page}")]
            for r in rows[:8]
        ]
        if not rows:
            title += "\n\nСовпадений пока нет."
        return title, buttons + [pages(key, page, len(rows) > 8), [("↕ Сортировка", "sort:" + key)]] + (
            [] if fav else [[("Фильтр статуса", "statuses"), ("Поиск по имени", "ask:query")]]
        ) + [[("📤 Выгрузить", "xfav" if fav else "exports")], [HOME]]
    if key == "sort":
        origin = parts[1]
        return "Сортировка результатов", grid(
            [(mark(k == p["sort"]) + v[0], f"order:{k}:{origin}") for k, v in SORT.items()]
        ) + [[("‹ Назад", origin)]]
    if key == "statuses":
        return "Показать записи со статусом", grid(
            [
                (v, "status:" + k)
                for k, v in {"all": "Все", **{k: v for k, v in STATUS.items() if k != "wait"}}.items()
            ]
        ) + [[("‹ Результаты", "results")]]
    if key == "card":
        r = await owned(s, Result, u.id, parts[1])
        back = ":".join(parts[2:]) or "results"
        rows = [
            [
                ("🔗 Открыть", "https://t.me/" + r.name),
                (("★ Убрать" if r.fav else "⭐ Сохранить"), f"star:{r.id}"),
            ],
            [("🔄 Перепроверить", f"again:{r.id}"), ("📡 Следить", f"follow:{r.id}")],
        ]
        if r.status == "collect" or len(r.name) < 5:
            rows.append([("Fragment", "https://fragment.com/username/" + r.name)])
        return (
            f"@{r.name}\n{STATUS[r.status]}\n\n{r.score}/100 · {r.category} · {len(r.name)} симв.\n"
            f"{MODES[r.mode]} · {r.evidence}\nПроверено {date(r.checked)}\nВпервые {date(r.first)}"
        ), rows + [[("‹ К списку", back), HOME]]
    if key in ("exports", "xfav"):
        scope = "fav" if key == "xfav" else "all"
        return (
            "📤 Экспорт избранного" if scope == "fav" else "📤 Экспорт результатов по текущей выборке"
        ) + "\n\nTXT — список @имён. CSV и JSON включают статусы, оценки и даты.", [
            [(k.upper(), f"export:{scope}:{k}") for k in ("txt", "csv", "json")],
            [HOME],
        ]
    if key == "imports":
        return "📥 Импорт\n\nСписки — TXT в UTF-8, профили — JSON. До 256 КБ.", [
            [("Словарь", "ask:dict"), ("Список мониторинга", "ask:watchfile")],
            [("Профиль фильтров", "ask:profilefile")],
            [HOME],
        ]
    if key == "watches":
        page = getpage(parts)
        records = (
            await s.scalars(
                select(Watch)
                .where(Watch.uid == u.id)
                .order_by(Watch.id.desc())
                .offset(page * 8)
                .limit(9)
            )
        ).all()
        text = "📡 Мониторинг\nПервый ответ сохраняется как исходный статус. Следующие изменения попадают в историю."
        if not await setting(s, "monitor_on", True):
            text += "\n⏸ Приостановлен администратором."
        rows = [
            [(f"{STATUS.get(r.last, '🟡 Ожидание')} · @{r.name}", f"watchcard:{r.id}")]
            for r in records[:8]
        ]
        return text, rows + [
            pages(key, page, len(records) > 8),
            [("＋ Добавить", "ask:watch"), ("📥 Из TXT", "ask:watchfile")],
            [HOME],
        ]
    if key == "watchcard":
        r = await owned(s, Watch, u.id, parts[1])
        page = int(parts[2]) if len(parts) > 2 else 0
        history = (
            await s.scalars(
                select(History)
                .where(History.watch == r.id)
                .order_by(History.id.desc())
                .offset(page * 8)
                .limit(9)
            )
        ).all()
        lines = [
            date(h.at) + " · " + (STATUS[h.old] + " → " if h.old else "") + STATUS[h.new]
            for h in history[:8]
        ]
        return f"📡 @{r.name} · {MODES[r.mode]}\n{STATUS.get(r.last, '🟡 Ожидание')}\n\nИстория\n" + (
            "\n".join(lines) or "Ожидает первой проверки."
        ), [
            pages("watchcard:" + str(r.id), page, len(history) > 8),
            [("Удалить из мониторинга", f"confirm:unwatch:{r.id}")],
            [("‹ Мониторинг", "watches"), HOME],
        ]
    if key == "profiles":
        page = getpage(parts)
        rs = (
            await s.scalars(
                select(Profile).where(Profile.uid == u.id).order_by(Profile.id).offset(page * 8).limit(9)
            )
        ).all()
        return "🗂 Мои профили\nСохраните текущие фильтры и настройки генератора под своим названием.", [
            [(r.title, f"profile:{r.id}")] for r in rs[:8]
        ] + [
            pages(key, page, len(rs) > 8),
            [("＋ Сохранить текущие", "ask:profile"), ("Импорт JSON", "ask:profilefile")],
            [("‹ Фильтры", "filters"), HOME],
        ]
    if key == "profile":
        r = await owned(s, Profile, u.id, parts[1])
        return "🗂 " + r.title + "\n" + summary(Filters(**r.config["filters"])), [
            [("Применить", f"apply:{r.id}"), ("Обновить текущими", f"confirm:replace:{r.id}")],
            [("Переименовать", f"ask:rename:{r.id}"), ("Дублировать", f"ask:duplicate:{r.id}")],
            [("Экспорт JSON", f"profileout:{r.id}"), ("Удалить", f"confirm:delprofile:{r.id}")],
            [("‹ Профили", "profiles")],
        ]
    if key == "settings":
        return (
            f"🛠 Настройки\n\nПроверка: {MODES[p['mode']]}\nОповещения: {NOTIFY[p['notify']]} · от {p['threshold']}/100\nМониторинг: {p['interval'] // 60} мин. (минимум сервера: {(await setting(s, 'limits', LIMITS))['interval'] // 60} мин.)",
            [
                [("Проверка · " + MODES[p["mode"]], "mode")],
                [(mark(p["notify"] == k) + v, "notify:" + k) for k, v in NOTIFY.items()],
                [("Порог уведомлений", "ask:threshold"), ("Интервал", "ask:interval")],
                [HOME],
            ],
        )
    if key == "mode":
        return (
            "Режим проверки\n\nBot API видит публичные чаты. MTProto проверяет доступность обычного имени для аккаунта владельца. Новые задачи используют выбранный режим. Для мониторинга смена режима задаёт новую исходную точку.",
            [[("Bot API", "usemode:bot"), ("MTProto", "usemode:mt")], [("‹ Настройки", "settings")]],
        )
    if key == "stats":
        counts = (
            await s.execute(
                select(Result.status, func.count()).where(Result.uid == u.id).group_by(Result.status)
            )
        ).all()
        checks = await s.scalar(select(func.coalesce(func.sum(Job.checked), 0)).where(Job.uid == u.id))
        return (
            f"📊 Статистика\n\nОбработано в поисках: {checks}\nУникальных имён: {sum(n for _, n in counts)}\n"
            + "\n".join(f"{STATUS[k]}: {n}" for k, n in counts)
            + f"\n⭐ В избранном: {await count(s, Result, Result.uid == u.id, Result.fav.is_(True))}\n📡 В мониторинге: {await count(s, Watch, Watch.uid == u.id)}",
            [[HOME]],
        )
    if key == "help":
        return (
            f"❔ Username Finder\n\nВаш Telegram ID: {u.id}\n\n1. Выберите длину, тематику и рейтинг в фильтрах.\n2. В генераторе посмотрите примеры и задайте объём.\n3. Запустите поиск. Карточка содержит ответ API и время проверки.\n\nBot API не подтверждает свободу имени. MTProto требует подключения владельцем. Для коротких имён проверяется отдельный коллекционный режим. Рейтинг — локальная эвристика от 0 до 100.\n\nПример: длина 5, цифры включены, маска LLLLD. Для ABABA используйте «Шаблон повторов».\n\nСохраните фильтры как профиль. /start возвращает в меню.",
            [[HOME]],
        )
    if key == "confirm":
        return "Подтвердить действие?\n\n" + {
            "unwatch": "Удалить имя и историю наблюдений.",
            "replace": "Записать текущие фильтры в этот профиль.",
            "delprofile": "Удалить профиль.",
            "stopall": "Остановить поиски, очередь перепроверок и мониторинг.",
            "cleardict": "Очистить общий словарь.",
        }[parts[1]], [
            [
                ("Подтвердить", "do:" + ":".join(parts[1:])),
                (
                    "Отмена",
                    {
                        "unwatch": "watches",
                        "replace": "profiles",
                        "delprofile": "profiles",
                        "stopall": "admin",
                        "cleardict": "admin",
                    }[parts[1]],
                ),
            ]
        ]
    if key == "admin":
        if u.id != app.owner:
            raise ValueError("Только для владельца.")
        limits = await setting(s, "limits", LIMITS)
        total = await s.scalar(select(func.coalesce(func.sum(Job.checked), 0)))
        api_count = await setting(s, "api_calls", 0)
        return (
            f"🛠 Управление ботом\n\nПользователей: {await count(s, User)} · Ограничено: {await count(s, User, User.banned.is_(True))}\nАктивных поисков: {await count(s, Job, Job.state == 'run')} · Проверено в поисках: {total}\nЗапросов проверки API: {api_count}\n"
            f"Bot API: получение обновлений работает\nMTProto: {'подключён' if app.checker.mt and app.checker.mt.is_connected() else 'нет подключения'}\n"
            f"Интервал API: {limits['gap']} с · Лимит поиска: {limits['target']}\nИмен в мониторинге на человека: {limits['watch']} · Интервал от {limits['interval'] // 60} мин\n"
            f"Общий словарь: {len(await setting(s, 'dictionary', []))} слов"
        ), [
            [("Лимиты", "ask:limits"), ("Журнал ошибок", "errors")],
            [("Дополнить словарь", "ask:shared"), ("Очистить словарь", "confirm:cleardict")],
            [("Блокировать ID", "ask:ban"), ("Разблокировать", "ask:unban")],
            [("Резервная копия БД", "backup"), ("Остановить все", "confirm:stopall")],
            [("Включить мониторинг", "monitoron")],
            [HOME],
        ]
    if key == "errors" and u.id == app.owner:
        rs = (await s.scalars(select(Incident).order_by(Incident.id.desc()).limit(20))).all()
        return "Журнал ошибок\n\n" + (
            "\n".join(f"{date(r.at)} · {r.message}" for r in rs) or "Ошибок пока нет."
        ), [[("‹ Администратор", "admin")]]
    raise ValueError("Откройте меню заново.")
