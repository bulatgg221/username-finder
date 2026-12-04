import re

from .filters import VOWELS, pronounceable


def rarity(name, lex):
    size = len(name)
    score = 55 - max(0, size - 5) * 3 + max(0, 5 - size) * 3
    score += 23 * (name in lex.known) + 9 * pronounceable(name)
    # Fixed editorial weights for naming niches; no market data is involved.
    theme_bonus = 0
    weights = {"gaming": 7, "tech": 7, "space": 6, "crypto": 6, "minimal": 5}
    for key, group in lex.themes.items():
        if any(len(w) >= 3 and w in name for w in group):
            theme_bonus = max(theme_bonus, weights.get(key, 4))
    score += theme_bonus + 8 * (name == name[::-1])
    score += 7 * (len(set(name)) in (1, 2))
    vowel_ratio = sum(c in VOWELS for c in name) / size
    if 0.25 <= vowel_ratio <= 0.65:
        score += 6
    if name.isalpha() and not pronounceable(name) and len(set(name)) > 2:
        score -= 17
    score -= 5 * name.count("_") + 4 * sum(c.isdigit() for c in name)
    if re.search(r"(\d)\1{2,}", name):
        score += 9
    if re.search(r"\d{4,}", name) and len(set(name[-4:])) > 1:
        score -= 14
    return max(0, min(100, score))
