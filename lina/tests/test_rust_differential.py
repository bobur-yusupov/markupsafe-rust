"""Differential tests of ``_escape_inner`` against the C reference."""

from __future__ import annotations

import collections.abc as cabc
import random
import sys
import typing as t
from types import ModuleType

import pytest
from lina_support import check_same
from lina_support import short
from lina_support import SPECIALS

CASES: dict[str, list[str]] = {
    "empty": [""],
    "ascii": ["a", "hello world", "0123456789 ABC xyz", "\t\r\n\x0b\x0c\x7f", "#;=/`"],
    "single_special": list(SPECIALS),
    "special_in_context": [
        f"{left}{c}{right}"
        for c in SPECIALS
        for left, right in (("a", ""), ("", "a"), ("a", "b"))
    ],
    "consecutive_specials": [
        SPECIALS,
        SPECIALS[::-1],
        SPECIALS * 20,
        *[c * n for c in SPECIALS for n in (2, 3, 17)],
    ],
    "mixed_html": [
        "<a href=\"/x?a=1&b='2'\">link</a>",
        "<script>alert('x' && \"y\")</script>",
        "<!-- c --><p class=a>1 < 2 > 0</p>",
    ],
    "already_escaped": [
        "&amp;",
        "&lt;b&gt;",
        "&#39;&#34;",
        "&amp;amp;",
        "no specials; amp; lt; #39;",
    ],
    "german": ["Grüße, Jürgen", "Äpfel & Öl <für> 'Straße'", 'ẞ "groß"'],
    "latin1": [
        "".join(map(chr, range(0x80, 0x100))),
        "café",
        "café <crème> & 'brûlée'",
        "\xa0\xab\xbb",
        "\xff&\x80",
    ],
    "cyrillic": ["Привет, мир", "<тег a='Ё'> & \"ё\""],
    "cjk": ["漢字かなカナ한글", "中<文>&'字'\"", "\uff1c\uff1e\uff06\uff07\uff02"],
    "emoji": [
        "😀",
        "👩\u200d👩\u200d👧 🇺🇿",
        "<😀>&'👍🏽'\"",
        "\U0010ffff",
        "&\U0001f600",
    ],
    "nul": [
        "\x00",
        "\x00\x00",
        "a\x00b",
        "\x00<\x00>\x00",
        "é\x00&",
        "漢\x00'",
        '😀\x00"',
    ],
    "surrogate_unchanged": [
        "\ud800",
        "\udbff",
        "\udc00",
        "\udfff",
        "\udc00\ud800",
        "\ud83d\ude00",
        "a\ud800é漢",
        "😀\ud800",
        "\ud83d\ude00😀",
    ],
    "surrogate_changed": [
        "<\ud800>",
        "\udfff&",
        "\udc00'\ud800",
        "\ud83d\ude00<",
        "\ud83d<\ude00",
        'é\udc80"',
        "😀&\udfff",
    ],
    "width_boundaries": [
        text
        for c in ("\x7f", "\x80", "\xff", "\u0100", "\uffff", "\U00010000")
        for text in (c, f"{c}<", f">{c}", f"a{c}&{c}b")
    ],
}


@pytest.mark.parametrize("category", CASES)
def test_category(c_module: ModuleType, rust_module: ModuleType, category: str) -> None:
    for s in CASES[category]:
        check_same(c_module._escape_inner, rust_module._escape_inner, s)


def test_adjacent_surrogates_stay_two_code_points(
    rust_module: ModuleType,
) -> None:
    result = rust_module._escape_inner("\ud83d\ude00<")
    assert [ord(c) for c in result[:2]] == [0xD83D, 0xDE00]
    assert len(result) == 2 + len("&lt;")


# One filler per storage width, plus lone surrogates.
FILLERS = {
    "ascii": "abcdefgh",
    "latin1": "abcdéfgÿ",
    "ucs2": "abcd漢字Яж",
    "ucs4": "abcd😀漢é\U0010ffff",
    "surrogates": "abcd\ud800\udfff漢é",
}
LARGE_SIZE = 1 << 20


@pytest.mark.parametrize("filler", FILLERS.values(), ids=FILLERS.keys())
def test_large(c_module: ModuleType, rust_module: ModuleType, filler: str) -> None:
    plain = filler * (LARGE_SIZE // len(filler))

    for s in (
        plain,
        f"<{plain}",
        f"{plain}>",
        (plain[:1000] + "&") * (LARGE_SIZE // 1001),
        SPECIALS * (LARGE_SIZE // len(SPECIALS)),
    ):
        check_same(c_module._escape_inner, rust_module._escape_inner, s)


def test_all_code_points(c_module: ModuleType, rust_module: ModuleType) -> None:
    """Every code point, in blocks. Blocks do not mix storage widths, so each
    code point is handled in the width it is normally stored in.
    """
    for start in range(0, sys.maxunicode + 1, 0x80):
        block = "".join(map(chr, range(start, start + 0x80)))
        check_same(c_module._escape_inner, rust_module._escape_inner, block)
        check_same(c_module._escape_inner, rust_module._escape_inner, f"{block}<")


class Plain(str):
    pass


class Hostile(str):
    """Overrides that a backend must not consult."""

    def encode(self, *args: t.Any, **kwargs: t.Any) -> bytes:
        return b"<hostile>"

    def replace(self, *args: t.Any, **kwargs: t.Any) -> str:
        return "<hostile>"

    def translate(self, *args: t.Any, **kwargs: t.Any) -> str:
        return "<hostile>"

    def __str__(self) -> str:
        return "<hostile>"

    def __len__(self) -> int:
        return 0

    def __iter__(self) -> cabc.Iterator[str]:
        return iter("<hostile>")

    def __getitem__(self, key: t.Any) -> str:
        return "<"


class Raising(str):
    def encode(self, *args: t.Any, **kwargs: t.Any) -> bytes:
        raise RuntimeError("encode called")

    def __str__(self) -> str:
        raise RuntimeError("__str__ called")

    def __len__(self) -> int:
        raise RuntimeError("__len__ called")

    def __iter__(self) -> cabc.Iterator[str]:
        raise RuntimeError("__iter__ called")


@pytest.mark.parametrize("cls", [Plain, Hostile, Raising])
def test_str_subclass(
    c_module: ModuleType, rust_module: ModuleType, cls: type[str]
) -> None:
    for category in CASES.values():
        for text in category:
            check_same(c_module._escape_inner, rust_module._escape_inner, cls(text))


SEED = 0x11A_2026
RANDOM_CASES = 20_000

ALPHABETS = {
    "ascii": "abcXYZ019 .;#/=\t\n\x00\x7f",
    "latin1": "abc \x00\x7f\x80\xa0éüß\xff",
    "ucs2": "ab \x00é\u0100ЯжÄ漢字\u2028\ud7ff\ue000\ufeff\uffff",
    "ucs4": "ab \x00é漢\U00010000😀👍\u200d\U0010ffff",
    "surrogates": "a\x00é漢😀\ud800\udbff\udc00\udfff\ud83d\ude00",
}


def _random_case(rng: random.Random, alphabet: str) -> str:
    size = rng.random()

    if size < 0.90:
        length = rng.randint(0, 40)
    elif size < 0.99:
        length = rng.randint(41, 300)
    else:
        length = rng.randint(301, 5000)

    density = rng.choice((0.0, 0.0, 0.02, 0.15, 0.6, 1.0))
    return "".join(
        rng.choice(SPECIALS) if rng.random() < density else rng.choice(alphabet)
        for _ in range(length)
    )


def test_random_differential(c_module: ModuleType, rust_module: ModuleType) -> None:
    rng = random.Random(SEED)
    total = 0
    changed = dict.fromkeys(ALPHABETS, 0)
    unchanged = dict.fromkeys(ALPHABETS, 0)

    for index in range(RANDOM_CASES):
        kind = rng.choice(list(ALPHABETS))
        s = _random_case(rng, ALPHABETS[kind])

        if rng.random() < 0.05:
            s = Plain(s)

        try:
            was_changed = check_same(
                c_module._escape_inner, rust_module._escape_inner, s
            )
        except Exception as e:
            raise AssertionError(
                f"seed={SEED:#x} case={index} alphabet={kind} input={short(s)}\n{e}"
            ) from e

        total += 1
        (changed if was_changed else unchanged)[kind] += 1

    print(f"seed={SEED:#x} total={total} changed={changed} unchanged={unchanged}")
    assert total >= 10_000
    assert sum(changed.values()) >= 4_000
    assert sum(unchanged.values()) >= 4_000
    assert min(*changed.values(), *unchanged.values()) >= 500
