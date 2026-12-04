import pytest
from pydantic import ValidationError

from core.filters import Filters, mask_match, pattern_match
from core.generator import Generator
from core.lexicon import Lexicon, words
from core.rarity import rarity


@pytest.mark.parametrize(
    "mask,low,high,example",
    [
        ("LLLLD", 5, 5, "abcd5"),
        ("LL_LL", 5, 5, "ab_cd"),
        ("dark*", 5, 8, "darkness"),
        ("*ton", 5, 8, "myton"),
        ("*gram*", 5, 9, "mygramx"),
        ("CVLVD", 5, 5, "vexa1"),
        ("*a*b*", 5, 7, "zaaabzz"),
    ],
)
def test_masks(mask, low, high, example):
    f = Filters(mask=mask, low=low, high=high, digits=True, underscore=True)
    g = Generator(f, Lexicon(), 52)
    assert mask_match(example, mask)
    names = [n for i in range(200) if g.evaluate(n := g.make(i))]
    assert names and all(mask_match(n, mask) and low <= len(n) <= high for n in names)


@pytest.mark.parametrize("p", ["ABABA", "AABBA", "AAAAA", "ABCDE"])
def test_repeat_pattern(p):
    g = Generator(Filters(pattern=p, low=5, high=5, clean=False), Lexicon(), 32)
    names = [g.make(i) for i in range(min(g.bounds, 100))]
    assert all(pattern_match(n, p) for n in names)
    assert len(names) == len(set(names))
    assert not pattern_match("aaaaa", "ABABA")


def test_deterministic_position_and_exhaustion():
    f = Filters(mask="abcLD", digits=True)
    g = Generator(f, Lexicon(), 5)
    assert g.bounds == 260
    assert len(set(g.make(i) for i in range(g.bounds))) == 260
    assert g.make(41) == Generator(f, Lexicon(), 5).make(41)


def test_dictionary_and_profiles():
    lex = Lexicon(custom=["starlit"], categories={"Музыка": ["beat"]})
    assert words("звезда, Луна луна") == ["zvezda", "luna"]
    f = Filters(sources=["custom"], algorithms=["word"], low=5, high=8)
    g = Generator(f, lex, 5)
    assert g.bounds == 1 and g.make(0) == "starlit" and g.evaluate("starlit")
    assert rarity("frost", lex) > rarity("zxqkp", lex) > rarity("user928461", lex)


def test_combinations_and_validation():
    with pytest.raises(ValidationError):
        Filters(mask="LLLLL", pattern="ABABA")
    with pytest.raises(ValidationError):
        Filters(low=4)
    with pytest.raises(ValidationError):
        Filters(low=8, high=5)
    g = Generator(
        Filters(low=5, high=10, prefix="v", must=["ton"], exclude=["bad"], suffix="x", score=0),
        Lexicon(),
        25,
    )
    names = [n for i in range(150) if g.evaluate(n := g.make(i))]
    assert names and all(
        n.startswith("v") and n.endswith("x") and "ton" in n and "bad" not in n for n in names
    )


@pytest.mark.parametrize(
    "feature",
    [
        "letters",
        "alnum",
        "repeat",
        "alternate",
        "pal",
        "sound",
        "minimal",
        "gaming",
        "word",
        "names",
        "brand",
        "under",
        "sequence",
        "digits",
    ],
)
def test_each_type_has_candidates(feature):
    g = Generator(
        Filters(low=5, high=10, features=[feature], digits=True, underscore=True), Lexicon(), 15
    )
    assert any(g.evaluate(g.make(i)) for i in range(1200))


@pytest.mark.parametrize(
    "alg", ["word", "sound", "pair", "leet", "abbr", "initials", "mirror", "suffix", "prefix", "random"]
)
def test_algorithms(alg):
    g = Generator(Filters(algorithms=[alg], digits=True, low=5, high=12), Lexicon(), 19)
    assert any(g.evaluate(g.make(i)) for i in range(600))


def test_theme_and_synonyms():
    g = Generator(Filters(theme="space", must=["moon"], low=5, high=12), Lexicon(), 4)
    assert any(g.evaluate(g.make(i)) for i in range(100))
    g = Generator(Filters(synonym="frost", low=5, high=10), Lexicon(), 4)
    assert any(g.evaluate(g.make(i)) for i in range(100))
