import re
import string

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LETTERS = string.ascii_lowercase
VOWELS = "aeiouy"
CONS = "".join(c for c in LETTERS if c not in VOWELS)
SETS = {"L": LETTERS, "D": string.digits, "V": VOWELS, "C": CONS}
ALGORITHMS = {
    "word": "Словарный",
    "sound": "Фонетический",
    "pair": "Два слова",
    "leet": "Замена символов",
    "abbr": "Сокращения",
    "initials": "Аббревиатуры",
    "mirror": "Симметричный",
    "suffix": "Суффиксы",
    "prefix": "Префиксы",
    "random": "Случайный",
}
FEATURES = {
    "letters": "Только буквы",
    "alnum": "Буквы и цифры",
    "repeat": "Повторы",
    "alternate": "Чередование",
    "pal": "Палиндром",
    "sound": "Произносимые",
    "minimal": "Минималистичные",
    "gaming": "Игровые",
    "word": "Словарные",
    "names": "Имена",
    "brand": "Брендоподобные",
    "under": "Подчёркивание",
    "sequence": "Последовательности",
    "digits": "Повтор цифр",
}
SOURCES = {"en": "Английский", "ru": "Транслит", "custom": "Мой и общий словари"}


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low: int = Field(default=5, ge=1, le=32)
    high: int = Field(default=8, ge=1, le=32)
    collectible: bool = False
    digits: bool = False
    underscore: bool = False
    features: list[str] = Field(default_factory=list)
    algorithms: list[str] = Field(default_factory=lambda: ["word", "sound", "pair", "suffix", "prefix"])
    sources: list[str] = Field(default_factory=lambda: ["en", "custom"])
    theme: str = Field(default="", max_length=32)
    must: list[str] = Field(default_factory=list, max_length=12)
    exclude: list[str] = Field(default_factory=list, max_length=60)
    prefix: str = ""
    suffix: str = ""
    synonym: str = ""
    mask: str = Field(default="", max_length=40)
    pattern: str = Field(default="", max_length=32)
    clean: bool = True
    score: int = Field(default=0, ge=0, le=100)
    target: int = Field(default=50, ge=1, le=10000)

    @field_validator("prefix", "suffix", "synonym")
    @classmethod
    def token(cls, v):
        if not re.fullmatch("[a-z0-9_]{0,32}", v):
            raise ValueError("Введите латиницу, цифры или _.")
        return v

    @field_validator("must", "exclude")
    @classmethod
    def tokens(cls, vals):
        for v in vals:
            if not v:
                raise ValueError("Пустое слово")
            cls.token(v)
        return list(dict.fromkeys(vals))

    @model_validator(mode="after")
    def valid(self):
        if self.low > self.high or (not self.collectible and self.low < 5):
            raise ValueError("Обычный режим: длина 5–32. Минимум не больше максимума.")
        for values, allowed in [
            (self.algorithms, ALGORITHMS),
            (self.features, FEATURES),
            (self.sources, SOURCES),
        ]:
            if len(values) != len(set(values)) or set(values) - allowed.keys():
                raise ValueError("Неизвестный или повторный параметр.")
        if not self.algorithms or not self.sources:
            raise ValueError("Оставьте хотя бы один алгоритм и источник.")
        if not re.fullmatch("[a-z0-9_LDVC*]*", self.mask) or not re.fullmatch("[A-Z]*", self.pattern):
            raise ValueError("Проверьте обозначения маски или шаблона.")
        if self.mask and self.pattern:
            raise ValueError("Выберите один режим шаблона.")
        if self.mask.count("*") > 4:
            raise ValueError("До четырёх звёздочек.")
        if self.pattern and not self.low <= len(self.pattern) <= self.high:
            raise ValueError("Длина шаблона вне диапазона.")
        if self.mask:
            fixed = len(self.mask.replace("*", ""))
            if fixed > self.high or ("*" not in self.mask and fixed < self.low):
                raise ValueError("Маска вне диапазона длины.")
        return self


def shape_ok(name):
    return bool(re.fullmatch("[a-z][a-z0-9_]{0,31}", name)) and not name.endswith("_")


def mask_match(name, mask):
    # A bounded dynamic program also handles consecutive wildcard positions.
    states = {0}
    for c in mask:
        if c == "*":
            states = set(range(min(states), len(name) + 1)) if states else set()
        else:
            states = {i + 1 for i in states if i < len(name) and name[i] in SETS.get(c, c)}
    return len(name) in states


def pattern_match(name, pattern):
    return len(name) == len(pattern) and len(set(zip(name, pattern))) == len(set(name)) == len(
        set(pattern)
    )


def pronounceable(n):
    return (
        n.isalpha()
        and any(c in VOWELS for c in n)
        and not re.search(f"[{CONS}]{{4}}|[{VOWELS}]{{4}}", n)
    )
