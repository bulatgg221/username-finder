import math
import random
import re
import string

from .filters import (
    FEATURES,
    LETTERS,
    SETS,
    VOWELS,
    mask_match,
    pattern_match,
    pronounceable,
    shape_ok,
)
from .rarity import rarity

ONSETS = (
    "v",
    "l",
    "n",
    "r",
    "s",
    "m",
    "t",
    "k",
    "z",
    "f",
    "b",
    "d",
    "j",
    "p",
    "ch",
    "st",
    "fl",
    "br",
    "tr",
    "sh",
)
NUCLEI = ("a", "e", "i", "o", "u", "a", "e", "i", "ai", "ae", "au", "ia", "io")
CODAS = ("", "", "", "n", "r", "s", "x", "l", "m", "th")


def phonetic(size, r):
    """Build syllables, keeping consonant clusters and vowel pairs pronounceable."""
    out = ""
    if r.randrange(5) == 0:
        out = r.choice("aeio")
    while len(out) < size:
        left = size - len(out)
        if left == 1:
            out += r.choice("nrsxlm" if out and out[-1] in VOWELS else "aeio")
            break
        onset = r.choice([s for s in ONSETS if len(s) < left])
        nucleus = r.choice([s for s in NUCLEI if len(onset + s) <= left])
        out += onset + nucleus
        coda = r.choice(CODAS)
        if len(out + coda) <= size:
            out += coda
    return out


def indexed_chars(pools, index, seed):
    total = math.prod(map(len, pools))
    if not total:
        return ""
    step = 2 * seed + 1
    while math.gcd(step, total) != 1:
        step += 2
    value = (index * step + seed) % total
    out = []
    for pool in pools:
        value, digit = divmod(value, len(pool))
        out.append(pool[digit])
    return "".join(out)


class Generator:
    def __init__(self, f, lex, seed):
        self.f, self.lex, self.seed = f, lex, seed
        self.pool = lex.pool(f)
        random.Random(seed).shuffle(self.pool)
        self.pool_set = set(self.pool)
        self.alphabet = LETTERS + (string.digits if f.digits else "") + ("_" if f.underscore else "")
        self.bounds = None
        self.exact_words = None
        if "word" in f.features or "names" in f.features:
            self.exact_words = list(lex.themes["names"]) if "names" in f.features else self.pool
            self.bounds = len(self.exact_words)
        elif f.pattern:
            self.bounds = (
                math.perm(len(self.alphabet), len(set(f.pattern)))
                if len(set(f.pattern)) <= len(self.alphabet)
                else 0
            )
        elif f.mask and "*" not in f.mask:
            fixed_pools = self.mask_pools(f.mask)
            self.bounds = math.prod(map(len, fixed_pools)) if fixed_pools else 0
            if self.bounds and (f.must or f.theme or f.synonym):
                self.bounds = None
        elif f.algorithms == ["word"] and not (
            f.mask or f.pattern or f.features or f.must or f.prefix or f.suffix
        ):
            self.bounds = len(self.pool)

    def mask_pools(self, mask):
        pools = []
        for i, token in enumerate(mask):
            charset = self.alphabet if token == "?" else SETS.get(token, token)
            pools.append("".join(c for c in charset if c in self.alphabet and (i or c in LETTERS)))
        for start, word in [(0, self.f.prefix), (len(pools) - len(self.f.suffix), self.f.suffix)]:
            if word and not self.place(pools, word, start):
                return []
        return pools

    @staticmethod
    def place(pools, word, start):
        if start < 0 or start + len(word) > len(pools):
            return False
        if any(c not in pools[start + j] for j, c in enumerate(word)):
            return False
        pools[start : start + len(word)] = list(word)
        return True

    def guided_mask(self, pools, i, r):
        if not pools or not all(pools):
            return ""
        words = list(self.f.must)
        for group in [self.lex.themes.get(self.f.theme, []), self.lex.synonyms.get(self.f.synonym, [])]:
            if group:
                words.append(r.choice(group))
        for word in sorted(set(words), key=lambda word: (-len(word), word)):
            offsets = list(range(len(pools) - len(word) + 1))
            r.shuffle(offsets)
            if not any(self.place(pools, word, k) for k in offsets):
                return ""
        return indexed_chars(pools, i, self.seed)

    def special(self, i, r, size):
        f = self.f
        if f.pattern:
            keys = list(dict.fromkeys(f.pattern))
            pool = list(self.alphabet)
            r0 = random.Random(self.seed)
            r0.shuffle(pool)
            digits = []
            for _ in keys:
                i, digit = divmod(i, len(pool))
                digits.append(pool.pop(digit))
            table = dict(zip(keys, digits))
            return "".join(table[c] for c in f.pattern)
        if f.mask:
            mask = f.mask
            if "*" in mask:
                fixed = len(mask.replace("*", ""))
                size = r.randint(max(f.low, fixed), f.high)
                widths = [0] * mask.count("*")
                for _ in range(size - fixed):
                    widths[r.randrange(len(widths))] += 1
                tokens = []
                for c in mask:
                    tokens.extend(["?"] * widths.pop(0) if c == "*" else [c])
                return self.guided_mask(self.mask_pools(tokens), i, r)
            return self.guided_mask(self.mask_pools(mask), i, r)
        features = set(f.features)
        if "alternate" in features:
            a, b = r.sample(LETTERS, 2)
            return ((a + b) * size)[:size]
        if "sequence" in features:
            direction = r.choice([LETTERS, LETTERS[::-1]])
            start = r.randrange(max(1, 27 - size))
            return direction[start : start + size]
        if "pal" in features or "repeat" in features and i % 3 == 0:
            if "repeat" in features and i % 3 == 0:
                return r.choice(LETTERS) * size
            half = "".join(r.choice(LETTERS) for _ in range((size + 1) // 2))
            return half + half[: size // 2][::-1]
        return None

    def make(self, i):
        f = self.f
        if self.exact_words is not None:
            return self.exact_words[(i + self.seed) % len(self.exact_words)] if self.exact_words else ""
        r = random.Random((self.seed << 48) + i)
        size = r.randint(f.low, f.high)
        special = self.special(i, r, size)
        if special is not None:
            return special
        alg = f.algorithms[i % len(f.algorithms)]
        pool = self.pool
        if "names" in f.features:
            pool = self.lex.themes["names"]
        elif "gaming" in f.features:
            pool = self.lex.themes["gaming"]
        if "word" in f.features:
            alg = "word"
        if not pool and alg in ("word", "pair", "suffix", "prefix", "leet", "abbr", "initials"):
            return ""
        word = pool[(i // len(f.algorithms) + self.seed) % len(pool)] if pool else ""
        if alg == "word":
            base = word
        elif alg == "sound":
            base = phonetic(size, r)
        elif alg == "pair":
            base = word + r.choice(pool)
        elif alg == "leet":
            table = {"a": "4", "e": "3", "i": "1", "o": "0", "s": "5", "t": "7"}
            positions = [j for j, c in enumerate(word) if c in table and j]
            if not positions:
                return ""
            j = r.choice(positions)
            base = word[:j] + table[word[j]] + word[j + 1 :]
        elif alg == "initials":
            base = "".join(r.choice(pool)[0] for _ in range(size))
        elif alg == "abbr":
            base = word[0] + "".join(c for c in word[1:] if c not in VOWELS)
            if len(base) < size:
                base += r.choice(("x", "ly", "ix", "io"))
        elif alg == "mirror":
            half = "".join(r.choice(LETTERS) for _ in range((size + 1) // 2))
            base = half + half[: size // 2][::-1]
        elif alg == "suffix":
            base = word + r.choice(
                ("x", "io", "en", "ix", "er", "ly", "ra", "on", "is", "or", "a", "ex")
            )
        elif alg == "prefix":
            base = r.choice(("x", "im", "neo", "de", "re", "my", "un", "a", "ex", "go")) + word
        else:
            base = r.choice(LETTERS) + "".join(r.choice(self.alphabet) for _ in range(size - 1))
        if (
            f.theme
            and word
            and alg != "initials"
            and not any(w in base for w in self.lex.themes.get(f.theme, ()))
        ):
            base = word + base
        if f.synonym and word not in base:
            base = word + base
        if "repeat" in f.features and base:
            base = base[:1] + base
        if "under" in f.features and "_" not in base:
            base = base[: max(1, len(base) // 2)] + "_" + base[max(1, len(base) // 2) :]
        if "digits" in f.features:
            base += r.choice(string.digits) * r.randint(2, 3)
        elif "alnum" in f.features and not any(c.isdigit() for c in base):
            base += r.choice(string.digits)
        left, right = f.prefix, f.suffix
        mid = "".join(w for w in f.must if w not in left and w not in right and w not in base)
        if left and base.startswith(left):
            base = base[len(left) :]
        if right and base.endswith(right):
            base = base[: -len(right)]
        room = f.high - len(left + mid + right)
        if room < 0:
            return ""
        if (left or right or mid) and len(base) > room:
            base = base[:room]
        return left + mid + base + right

    def evaluate(self, n):
        f, lex = self.f, self.lex
        if not (f.low <= len(n) <= f.high and shape_ok(n) and all(c in self.alphabet for c in n)):
            return
        if not n.startswith(f.prefix) or not n.endswith(f.suffix):
            return
        if any(w not in n for w in f.must) or any(w in n for w in f.exclude):
            return
        if f.clean and (
            re.search(r"[bcdfghjklmnpqrstvwxz]{5}", n)
            and len(set(n)) > 2
            or re.search(r"[ilo01]{4}", n)
            and len(set(n)) > 1
        ):
            return
        if f.mask and not mask_match(n, f.mask) or f.pattern and not pattern_match(n, f.pattern):
            return
        if f.theme and not any(w in n for w in lex.themes.get(f.theme, [])):
            return
        if f.synonym and not any(w in n for w in lex.synonyms.get(f.synonym, [])):
            return
        sound = pronounceable(n)
        checks = {
            "letters": n.isalpha(),
            "alnum": n.isalnum() and any(c.isdigit() for c in n),
            "repeat": bool(re.search(r"(.)\1", n)),
            "alternate": len(set(n)) == 2 and n[2:] == n[:-2],
            "pal": n == n[::-1],
            "sound": sound,
            "minimal": n.isalpha() and len(n) <= 6,
            "gaming": any(w in n for w in lex.themes["gaming"]),
            "word": n in self.pool_set,
            "names": n in lex.themes["names"],
            "brand": sound and n not in lex.known,
            "under": "_" in n,
            "sequence": n in LETTERS or n in LETTERS[::-1],
            "digits": bool(re.search(r"(\d)\1", n)),
        }
        if not all(checks[k] for k in f.features):
            return
        score = rarity(n, lex)
        if score < f.score:
            return
        category = next((FEATURES[k] for k in f.features if checks[k]), None) or (
            "Словарный"
            if n in lex.known
            else "Симметричный"
            if n == n[::-1]
            else "Произносимый"
            if sound
            else "Комбинация"
        )
        return score, category
