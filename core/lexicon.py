import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "dictionaries"
THEMES = dict(
    crypto="Криптовалюты",
    gaming="Игры",
    tech="Технологии",
    space="Космос",
    minimal="Минимализм",
    dark="Тёмная эстетика",
    finance="Финансы",
    nature="Природа",
    anime="Аниме",
    names="Имена",
)
RU = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        "a b v g d e yo zh z i y k l m n o p r s t u f kh ts ch sh shch - y - e yu ya".split(),
    )
)


def translit(text):
    return "".join(RU.get(ch, ch) for ch in text.lower()).replace("-", "")


def words(text, limit=3000):
    tokens = [translit(v) for v in re.split(r"[\s,;]+", text.strip()) if v]
    if len(tokens) > limit or any(not re.fullmatch("[a-z0-9_]{1,32}", t) for t in tokens):
        raise ValueError(f"Допустимо до {limit} слов из букв, цифр и подчёркиваний.")
    return list(dict.fromkeys(tokens))


@lru_cache(maxsize=1)
def builtin():
    load = lambda key: words((ROOT / (key + ".txt")).read_text("utf-8"))
    themes = json.loads((ROOT / "themes.json").read_text("utf-8"))
    themes.update({key: load(key) for key in ("crypto", "gaming", "names")})
    synonyms = {}
    for line in (ROOT / "synonyms.txt").read_text("utf-8").splitlines():
        group = line.split()
        for item in group:
            synonyms[item] = list(dict.fromkeys(synonyms.get(item, []) + group))
    return load("english"), load("russian"), themes, synonyms


class Lexicon:
    def __init__(self, custom=None, categories=None, global_words=()):
        eng, ru, base, self.synonyms = builtin()
        self.themes = {**base, **(categories or {})}
        self.sources = {"en": eng, "ru": ru, "custom": list(custom or []) + list(global_words)}
        self.known = set(eng) | set(ru) | set(self.sources["custom"])
        self.topic = {w for group in self.themes.values() for w in group}
        self.known.update(self.topic)

    def pool(self, f):
        src = (
            self.themes.get(f.theme, [])
            if f.theme
            else [w for k in f.sources for w in self.sources[k]]
            + ([w for g in self.themes.values() for w in g] if "en" in f.sources else [])
        )
        if f.synonym:
            return self.synonyms.get(f.synonym, [])
        return list(dict.fromkeys(src))
