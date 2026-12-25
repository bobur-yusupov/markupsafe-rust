"""Deterministic inputs for the Phase 6 benchmarks. Standard library only.

    spec = Spec("cyrillic", 1_000, 10)
    text = build(spec)              # same content in every process
    pool = fresh_copies(text, 100)  # distinct objects without cached UTF-8

METHODOLOGY.md explains the choices. ``python datasets.py`` checks every claim
made here, ``python datasets.py --list`` prints the matrices.

Terms: *size* is the length of the input in UTF-8 bytes, where a lone surrogate
counts as 3 bytes ("surrogatepass"). *Density* is the share of code points that
are one of the five special characters. *Kind* is the number of bytes per code
point in CPython's own storage (PEP 393).
"""

from __future__ import annotations

import hashlib
import random
import sys
from dataclasses import dataclass
from fractions import Fraction

SIZES = (10, 100, 1_000, 10_000, 100_000, 1_000_000, 10_000_000)
DENSITIES = (0, 1, 10, 50, 100)
SPECIALS = "<&\">'"  # an input with k < 5 specials gets the first k of these

# Long inputs are a random sequence of blocks of BLOCK code points, taken from
# at most DISTINCT different ones. 4000 makes 1% a whole number of specials. The
# pattern repeats only at block level, and 64 * 4000 = 256,000 independently
# shuffled positions are far more than a branch predictor can memorise.
BLOCK = 4_000
DISTINCT = 64


def _chars(first: int, last: int) -> str:
    return "".join(map(chr, range(first, last + 1)))


_LETTERS = _chars(0x61, 0x7A) + _chars(0x41, 0x5A)
_LATIN = _chars(0xC0, 0xD6) + _chars(0xD8, 0xF6) + _chars(0xF8, 0xFF)
_CYRILLIC = _chars(0x410, 0x44F)
_CJK = _chars(0x4E00, 0x9FA5)
_EMOJI = _chars(0x1F600, 0x1F64F) + _chars(0x1F680, 0x1F6C5)
# Low surrogates only, so no two of them can ever form a pair. This is the range
# that "surrogateescape" produces for undecodable file names.
_SURROGATES = _chars(0xDC80, 0xDCFF)

# Category: kind, then (weight, UTF-8 width, alphabet) of the ordinary text.
# The first entry is the one that determines the kind, and occurs at least once.
_ASCII_TEXT = ((16, 1, _LETTERS), (3, 1, " "), (1, 1, "0123456789.,;=/-"))
_MIX = {
    "ascii": (1, _ASCII_TEXT),
    "latin1": (1, ((5, 2, _LATIN), (12, 1, _LETTERS), (3, 1, " "))),
    "cyrillic": (2, ((17, 2, _CYRILLIC), (3, 1, " "))),
    "cjk": (2, ((1, 3, _CJK),)),
    "emoji": (4, ((1, 4, _EMOJI),)),
    "mixed": (
        4,
        (
            (1, 4, _EMOJI),
            (1, 3, _CJK),
            (1, 2, _CYRILLIC),
            (1, 2, _LATIN),
            (1, 1, _LETTERS),
        ),
    ),
    "surrogate": (2, ((2, 3, _SURROGATES), (15, 1, _LETTERS), (3, 1, " "))),
    # Only for the expansion stage.
    "surrogate_one": (2, _ASCII_TEXT),  # plus exactly one surrogate, at the end
    "ascii_letters": (1, ((1, 1, _LETTERS),)),
    # For the content matrix: as latin1 and cyrillic, with letters for spaces.
    "latin1_letters": (1, ((5, 2, _LATIN), (15, 1, _LETTERS))),
    "cyrillic_letters": (2, ((17, 2, _CYRILLIC), (3, 1, _LETTERS))),
}
CATEGORIES = ("ascii", "latin1", "cyrillic", "cjk", "emoji", "mixed", "surrogate")
EXTRA_CATEGORIES = (
    "surrogate_one",
    "ascii_letters",
    "latin1_letters",
    "cyrillic_letters",
)


@dataclass(frozen=True, order=True)
class Spec:
    category: str
    size: int
    density: int
    variant: int = 0  # other content with the same statistics

    @property
    def id(self) -> str:
        suffix = f"-v{self.variant}" if self.variant else ""
        return f"{self.category}-{self.size}b-d{self.density}{suffix}"

    @property
    def kind(self) -> int:
        return _MIX[self.category][0]

    @classmethod
    def parse(cls, text: str) -> Spec:
        category, size, density, *variant = text.split("-")
        return cls(
            category,
            int(size.removesuffix("b")),
            int(density.removeprefix("d")),
            int(variant[0].removeprefix("v")) if variant else 0,
        )


def _width(category: str) -> Fraction:
    """Mean UTF-8 bytes per ordinary code point."""
    mix = _MIX[category][1]
    return Fraction(sum(n * w for n, w, _ in mix), sum(n for n, _, _ in mix))


def _count_specials(spec: Spec, size: int) -> int:
    """The number of specials in `size` bytes, at least one if density > 0."""
    if not spec.density:
        return 0
    share = Fraction(spec.density, 100)
    points = size / (share + (1 - share) * _width(spec.category))
    return max(1, round(points * share))


def problem(spec: Spec) -> str | None:
    """Why this combination cannot be built faithfully, or None."""
    if spec.category not in _MIX:
        return "unknown category"
    if spec.size < 10 or not 0 <= spec.density <= 100:
        return "size or density out of range"
    if spec.density == 100 and not spec.category.startswith("ascii"):
        return "only specials: the string would be ASCII"
    # Rounding to whole characters must not change the density by over a third.
    share = Fraction(spec.density, 100)
    points = spec.size / (share + (1 - share) * _width(spec.category))
    got, want = _count_specials(spec, spec.size), points * share
    if want and abs(got - want) / want > Fraction(1, 3):
        return f"needs {float(want):.2f} specials, not a whole number"
    return None


def _specials(count: int, rng: random.Random) -> list[str]:
    """`count` specials, the five characters as equally often as possible."""
    chars = list((SPECIALS * (count // 5 + 1))[:count])
    rng.shuffle(chars)
    return chars


def _shuffled(filler: list[str], specials: int, rng: random.Random) -> str:
    chars = filler + _specials(specials, rng)
    rng.shuffle(chars)
    return "".join(chars)


def _block(spec: Spec, rng: random.Random) -> str:
    """BLOCK code points with exact shares, so all blocks have equal bytes."""
    specials = BLOCK * spec.density // 100
    left = BLOCK - specials
    mix = _MIX[spec.category][1]
    total = sum(weight for weight, _, _ in mix)
    filler: list[str] = []
    for weight, _, alphabet in mix[1:]:
        filler += rng.choices(alphabet, k=left * weight // total)
    filler += rng.choices(mix[0][2], k=left - len(filler))
    return _shuffled(filler, specials, rng)


def _tail(spec: Spec, size: int, rng: random.Random) -> str:
    """Exactly `size` bytes, close to the requested shares."""
    if not size:
        return ""
    specials = min(_count_specials(spec, size), size)
    left = size - specials
    mix = _MIX[spec.category][1]
    # One full cycle of the mix after another, the kind-defining class first.
    cycle = [(w, a) for weight, w, a in mix for _ in range(weight)]
    filler: list[str] = []
    while left:
        order = cycle[:1] + rng.sample(cycle[1:], len(cycle) - 1)
        for width, alphabet in order:
            if width <= left:
                filler.append(rng.choice(alphabet))
                left -= width
            elif len(order) == 1 or left < min(w for w, _ in cycle):
                filler += "x" * left  # at most 3 bytes of padding
                left = 0
            if not left:
                break
    return _shuffled(filler, specials, rng)


def build(spec: Spec) -> str:
    """A new string of exactly `spec.size` bytes, equal on every call."""
    if reason := problem(spec):
        raise ValueError(f"{spec.id}: {reason}")
    # Not hash(), which differs between processes.
    seed = hashlib.sha256(f"lina-phase6:{spec.id}".encode()).digest()
    rng = random.Random(int.from_bytes(seed[:8], "big"))
    size = spec.size
    end = ""
    if spec.category == "surrogate_one":
        end = "\udc80"
        size -= 3
    first = _block(spec, rng)
    # Lone surrogates make a plain encode() fail, so always "surrogatepass".
    count, rest = divmod(size, len(first.encode("utf-8", "surrogatepass")))
    if not count:
        return _tail(spec, size, rng) + end
    blocks = [first]
    blocks += (_block(spec, rng) for _ in range(min(count, DISTINCT) - 1))
    # Every distinct block once, then a random sequence of them.
    blocks += rng.choices(blocks, k=count - len(blocks))
    blocks.append(_tail(spec, rest, rng))
    return "".join(blocks) + end


def fresh_copy(s: str) -> str:
    """An equal but distinct object of the same kind, with no cached UTF-8.

    `s[:]`, `str(s)` and `"".join([s])` all return `s` itself. Concatenating two
    halves always allocates, takes the wider kind of the two, and never encodes.
    """
    if len(s) < 2:
        raise ValueError("strings shorter than 2 are shared by the interpreter")
    middle = len(s) // 2
    return s[:middle] + s[middle:]


def fresh_copies(s: str, count: int) -> list[str]:
    return [fresh_copy(s) for _ in range(count)]


# The cold/repass pools: all copies together stay inside the 1.25 MB L2 cache of
# a P-core, even after Rust has added its UTF-8 copies. From 1 MB per string
# that is impossible, and the minimum of 2 applies.
POOL_BYTES = 400_000
POOL_MAX = 1_000


def pool_count(spec: Spec) -> int:
    return min(POOL_MAX, max(2, POOL_BYTES // spec.size))


def touch(pool: list[str]) -> None:
    """Read every character, so that all backends start with equal CPU caches.

    hash() reads the internal storage and creates no UTF-8. It stores the hash
    in the object, which no backend looks at.
    """
    for s in pool:
        hash(s)


def storage_kind(s: str) -> int:
    """1, 2 or 4. Reads all of `s`, so do not call it in a timed region."""
    top = ord(max(s, default="\0"))
    return 1 if top < 0x100 else 2 if top < 0x10000 else 4


def _bare_size(s: str) -> int:
    """sys.getsizeof() of an equal string without cached UTF-8."""
    kind = storage_kind(s)
    sample = {1: "a" if s.isascii() else "\xe4", 2: "\u4e00", 4: "\U0001f600"}[kind]
    # A new object of two characters: header + 3 * kind, with the final NUL.
    header = sys.getsizeof(fresh_copy(sample * 2)) - 3 * kind
    return header + (len(s) + 1) * kind


def utf8_is_cached(s: str) -> bool:
    """Whether `s` holds a separate UTF-8 copy, without creating one.

    Always False for ASCII: there the string's own buffer is the UTF-8 form.
    """
    return sys.getsizeof(s) != _bare_size(s)


_TABLE = str.maketrans(
    {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&#34;", "'": "&#39;"}
)


def expected(s: str) -> str:
    """What every backend must return. Independent of all three, and slow."""
    return s.translate(_TABLE)


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", "surrogatepass")).hexdigest()


def describe(spec: Spec) -> dict[str, object]:
    """Statistics for the results. Computed on an object of its own."""
    s = build(spec)
    counts = {c: s.count(c) for c in SPECIALS}
    specials = sum(counts.values())
    # Each replacement is ASCII, so it adds as many bytes as code points.
    extra = 3 * (counts["<"] + counts[">"]) + 4 * (
        counts["&"] + counts['"'] + counts["'"]
    )
    data = s.encode("utf-8", "surrogatepass")
    return {
        "id": spec.id,
        "category": spec.category,
        "size": spec.size,
        "density": spec.density,
        "variant": spec.variant,
        "kind": storage_kind(s),
        "input_code_points": len(s),
        "input_bytes": len(data),
        "input_storage_bytes": len(s) * spec.kind,
        "output_code_points": len(s) + extra,
        "output_bytes": len(data) + extra,
        "specials": specials,
        "actual_density": 100 * specials / len(s),
        "surrogates": sum(s.count(c) for c in _SURROGATES),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


# --- Matrices ---------------------------------------------------------------

LATENCY_MAX = 10_000  # latency.py up to here, throughput.py above


@dataclass(frozen=True, order=True)
class Cell:
    """One thing to measure. Run once per backend and round."""

    spec: Spec
    function: str = "inner"  # or "escape", the public function
    scenario: str = "warm"  # or "pool", which yields "cold" and "repass"

    @property
    def id(self) -> str:
        return f"{self.function}/{self.scenario}/{self.spec.id}"

    @property
    def script(self) -> str:
        return "latency" if self.spec.size <= LATENCY_MAX else "throughput"


def _cells(function, scenarios, categories, sizes, densities) -> list[Cell]:
    return [
        Cell(spec, function, scenario)
        for scenario in scenarios
        for category in categories
        for size in sizes
        for density in densities
        if not problem(spec := Spec(category, size, density))
    ]


def _unique(cells: list[Cell]) -> list[Cell]:
    return list(dict.fromkeys(cells))


def pilot_matrix() -> list[Cell]:
    """The extremes, to validate the harness and to calibrate its cost."""
    return _unique(
        _cells("inner", ["warm"], ["ascii"], [10, 1_000, 10_000_000], [0, 10])
        + _cells("inner", ["pool"], ["cyrillic"], [100, 1_000_000], [0, 10])
        + _cells("inner", ["warm"], ["surrogate"], [10_000], [10])
        + _cells("escape", ["warm"], ["ascii"], [10], [10])
    )


def main_matrix() -> list[Cell]:
    both = ["warm", "pool"]
    other = [c for c in CATEGORIES if c != "ascii"]
    return _unique(
        # Size sweep.
        _cells("inner", ["warm"], ["ascii"], SIZES, [0, 10])
        + _cells("inner", both, ["cyrillic"], SIZES, [0, 10])
        # Density sweep.
        + _cells("inner", ["warm"], ["ascii"], [1_000, 1_000_000], DENSITIES)
        # Category sweep, with ASCII as the control group for "pool".
        + _cells("inner", both, other, [100, 10_000, 1_000_000], [0, 10])
        + _cells("inner", ["pool"], ["ascii"], [100, 10_000, 1_000_000], [0, 10])
        # Public function.
        + _cells("escape", ["warm"], ["ascii"], [10, 100, 1_000, 1_000_000], [0, 10])
        + _cells("escape", ["pool"], ["cyrillic"], [100, 1_000_000], [0, 10])
    )


def sensitivity_matrix() -> list[Cell]:
    """Cells for the A/A test and for C with -O3."""
    return _unique(
        _cells("inner", ["warm"], ["ascii"], SIZES, [0, 10])
        + _cells("inner", ["pool"], ["cyrillic"], [100, 10_000, 1_000_000], [0, 10])
        + _cells("inner", ["warm"], ["emoji"], [10_000], [0, 10])
        + _cells("escape", ["warm"], ["ascii"], [100], [0, 10])
    )


def malloc_matrix() -> list[Cell]:
    """Large changed strings, repeated with a fixed malloc policy."""
    return _cells("inner", ["warm"], ["ascii"], [100_000, 1_000_000, 10_000_000], [10])


def expansion_matrix() -> list[Cell]:
    """Unusual cases, only if the main matrix leaves time."""
    return _unique(
        _cells("inner", ["warm"], ["cyrillic"], [1_000, 1_000_000], [1, 50])
        + _cells("inner", ["warm"], ["surrogate"], [1_000, 10_000_000], [0, 10])
        + _cells("inner", ["warm"], ["surrogate_one"], [10_000, 1_000_000], [0, 10])
        + _cells("inner", ["warm"], ["ascii_letters"], [10_000], [0, 10])
        + [Cell(Spec("ascii", 1_000, 10, variant)) for variant in (1, 2, 3)]
    )


def content_matrix() -> list[Cell]:
    """The same text with and without spaces. Added after the review."""
    categories = [
        category + suffix
        for category in ("ascii", "latin1", "cyrillic")
        for suffix in ("", "_letters")
    ]
    return _cells("inner", ["warm"], categories, [100_000, 1_000_000], [0, 10])


MATRICES = {
    "pilot": pilot_matrix,
    "main": main_matrix,
    "sensitivity": sensitivity_matrix,
    "malloc": malloc_matrix,
    "expansion": expansion_matrix,
    "content": content_matrix,
}


# --- Self-check -------------------------------------------------------------


def _populate_cache(s: str) -> None:
    """Do what Rust does: ask CPython for the UTF-8 form."""
    import ctypes

    function = ctypes.pythonapi.PyUnicode_AsUTF8AndSize
    function.argtypes = [ctypes.py_object, ctypes.c_void_p]
    function.restype = ctypes.c_void_p
    function(s, None)


def _check_spec(spec: Spec) -> str:
    info = describe(spec)
    s = build(spec)
    big = spec.size > 1_000_000
    where = spec.id

    assert info["input_bytes"] == spec.size, where
    assert info["kind"] == spec.kind, where
    assert s.isascii() == spec.category.startswith("ascii"), where
    assert Spec.parse(where) == spec
    assert info["sha256"] == sha256(build(spec)), where
    assert bool(info["surrogates"]) == spec.category.startswith("surrogate"), where

    actual = info["actual_density"]
    if spec.size >= 1_000:
        assert abs(actual - spec.density) <= 0.1 * spec.density, (where, actual)
    else:
        assert abs(actual - spec.density) <= 0.35 * spec.density, (where, actual)
    if info["specials"] >= 5:
        assert all(c in s for c in SPECIALS), where

    # Building and describing must leave no cache behind, nor must copying,
    # touching or comparing.
    assert not utf8_is_cached(s), where
    pool = fresh_copies(s, 2)
    touch(pool)
    assert len({id(s), *map(id, pool)}) == 3, where
    for copy in pool:
        assert copy == s and not utf8_is_cached(copy), where
        assert big or storage_kind(copy) == spec.kind, where

    # Positive control: the detector does see a cache.
    if info["surrogates"]:
        try:
            _populate_cache(pool[0])
        except UnicodeEncodeError:
            pass
        else:
            raise AssertionError(where)
        assert not utf8_is_cached(pool[0]), where
    else:
        _populate_cache(pool[0])
        assert utf8_is_cached(pool[0]) != s.isascii(), where
    assert not utf8_is_cached(pool[1]) and not utf8_is_cached(s), where

    if not big:
        want = expected(s)
        assert len(want) == info["output_code_points"], where
        assert (want == s) == (spec.density == 0), where
        size = len(want.encode("utf-8", "surrogatepass"))
        assert size == info["output_bytes"], where
    return str(info["sha256"])


def _check_backend() -> str:
    """The backend of this environment, seen from outside."""
    import markupsafe

    module = markupsafe._escape_inner.__module__
    result = []
    for category in CATEGORIES:
        for density in (0, 10):
            spec = Spec(category, 1_000, density)
            s = build(spec)
            out = markupsafe._escape_inner(s)
            assert out == expected(s), spec.id
            assert (out is s) == (density == 0), spec.id
            assert str(markupsafe.escape(build(spec))) == out, spec.id
            # The result is a new object, so it must not carry a cache either.
            assert density == 0 or not utf8_is_cached(out), spec.id
            result.append(utf8_is_cached(s))
    cached = sum(result)
    return f"{module}: correct, leaves UTF-8 in {cached} of {len(result)} inputs"


def main() -> None:
    import time

    if "--list" in sys.argv:
        for name, matrix in MATRICES.items():
            for cell in matrix():
                print(name, cell.script, cell.id)
        return

    start = time.perf_counter()
    cells = [cell for matrix in MATRICES.values() for cell in matrix()]
    specs = sorted({cell.spec for cell in cells})
    digest = hashlib.sha256()
    for spec in specs:
        digest.update(f"{spec.id} {_check_spec(spec)}\n".encode())
    for spec in [
        Spec("ascii", 10, 1),
        Spec("cyrillic", 1_000, 100),
        Spec("latin1", 9, 0),
    ]:
        assert problem(spec), spec.id
    assert all(copy is short for short in ("a", "") for copy in (short[:], str(short)))

    print(f"python {sys.version.split()[0]}")
    for name, matrix in MATRICES.items():
        chosen = matrix()
        latency = sum(cell.script == "latency" for cell in chosen)
        print(
            f"{name}: {len(chosen)} cells"
            f" ({latency} latency, {len(chosen) - latency} throughput)"
        )
    print(f"{len(specs)} datasets checked, combined sha256 {digest.hexdigest()}")
    try:
        import markupsafe  # noqa: F401
    except ImportError:
        print("markupsafe is not installed, backend not checked")
    else:
        print(_check_backend())
    print(f"ok in {time.perf_counter() - start:.1f} s")


if __name__ == "__main__":
    main()
