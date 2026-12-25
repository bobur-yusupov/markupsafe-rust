"""The hot loops in the installed extension modules, from objdump.

Writes disassembly.txt. The addresses and notes below were made by reading the
code of exactly the binaries with these hashes, so any other hash is refused.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

C_HASHES = {
    "c": "c3e1c3f9418471695f8031f74535a1cbf92a0e3640efa1fdc96f87ec01b1a7ee",
    "c_o3": "92a7b38c50d6bd9a2cd7d4bc049e7a0aab13f5a077230fc9baf9e9b5bd4a3548",
}
RUST_HASH = "d1a85778bb6e3d337098067db5f6b6f6274c101ef9a86ae84ed381d6acf9c043"

# Address ranges [first, last) for the sampling profile. For C they come from
# the line table (addr2line: GET_DELTA or DO_ESCAPE), for Rust, which has no
# debug information, from reading the code.
C_REGIONS = [
    (0x11CA, 0x1223, "count pass"),
    (0x12C2, 0x131A, "count pass"),
    (0x13A2, 0x13FF, "count pass"),
    (0x126D, 0x12B8, "write pass"),
    (0x1353, 0x1398, "write pass"),
    (0x1438, 0x1478, "write pass"),
    (0x14E0, 0x1880, "write pass"),
]
RUST_REGIONS = [
    (0x1C43F, 0x1C492, "count pass"),
    (0x1CBDC, 0x1CC32, "count pass"),
    (0x1C685, 0x1C84A, "write pass"),
    (0x1C8AE, 0x1C904, "write pass"),
    (0x1CD99, 0x1CF33, "write pass"),
    (0x1CF6D, 0x1CFCC, "write pass"),
]
REGIONS = {
    C_HASHES["c"]: C_REGIONS,
    C_HASHES["c_o3"]: C_REGIONS,
    RUST_HASH: RUST_REGIONS,
}

# Loops: name, first address, address after the last instruction, notes.
C_LOOPS = [
    (
        "count pass, 1 byte per code point (GET_DELTA)",
        0x11E8,
        0x121A,
        {
            0x11E8: "characters below '<': is it a double quote?",
            0x11ED: "or & or '? One comparison for both",
            0x11F3: "  taken by space, digits and most punctuation",
            0x11F5: "\" & ' add 4",
            0x11F9: "end of input?",
            0x11FE: "loop entry: load ONE character",
            0x1205: "compare with '<'",
            0x1208: "  taken by <",
            0x120A: "  taken by everything below '<', INCLUDING SPACES AND DIGITS;"
            " not taken by letters",
            0x120C: "compare with '>'",
            0x120F: "  taken by letters and all of U+0080-00FF",
            0x1211: "< > add 3",
        },
    ),
    (
        "count pass, 2 bytes per code point",
        0x13C0,
        0x13F6,
        {
            0x13D8: "load ONE code point; otherwise the same branches",
            0x13E5: "  taken by spaces and digits, not by letters or Cyrillic",
        },
    ),
    (
        "count pass, 4 bytes per code point",
        0x12E0,
        0x1311,
        {0x12F6: "load ONE code point; otherwise the same branches"},
    ),
    (
        "write pass, 1 byte per code point (DO_ESCAPE), loop head",
        0x1290,
        0x12B4,
        {
            0x1290: "load ONE character",
            0x1295: 'one range check for " to >, ...',
            0x129A: "  ... taken by spaces and letters, not by digits and , . - / ; =",
            0x12B1: "indirect jump through a table, one target per special",
        },
    ),
    (
        "write pass, 1 byte, ordinary character and loop end",
        0x1618,
        0x162D,
        {0x1618: "ncopy++"},
    ),
    (
        "write pass, 1 byte, one of the five replacements",
        0x1640,
        0x165B,
        {
            0x1649: "copies the text since the last special; called even for length 0",
            0x164E: "the replacement: a single 4-byte store, no call",
        },
    ),
]
RUST_LOOPS = [
    (
        "count pass (escaped_len), inlined into the PyO3 wrapper",
        0x1C460,
        0x1C48F,
        {
            0x1C463: "end of input?",
            0x1C468: "loop entry: load ONE byte",
            0x1C46D: 'one range check for " to >, ...',
            0x1C475: "  ... taken by spaces, letters and all bytes from 0x80;"
            " not by digits and , . - / ; =",
            0x1C47B: "bit mask: is it one of the five?",
            0x1C47F: "  taken by digits and punctuation in the range",
            0x1C481: "extra length from a table, no branch per special",
            0x1C489: "saturating_add, no branch",
        },
    ),
    (
        "write pass (escape), search for the next special",
        0x1C6A0,
        0x1C6CB,
        {
            0x1C6B3: "load ONE byte",
            0x1C6BC: "same range check",
            0x1C6C9: "same bit mask",
        },
    ),
    (
        "write pass (escape), work per special",
        0x1C6CB,
        0x1C801,
        {
            0x1C6D8: "slice bounds check: overflow",
            0x1C6E3: "slice bounds check: end",
            0x1C6F0: "length of the replacement from a table",
            0x1C700: "pointer to the replacement from a table",
            0x1C722: "char boundary check at the start of the slice",
            0x1C742: "char boundary check at the end of the slice",
            0x1C760: "capacity check before the first push_str",
            0x1C769: "skips the copy if the text before the special is empty",
            0x1C784: "call 1: copies the text since the last special",
            0x1C7A8: "capacity check before the second push_str",
            0x1C7D4: "call 2: copies the 4 or 5 bytes of the replacement",
        },
    ),
]
# The loop above, up to the end of input, ends with a tail copy (not shown).


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def section_hash(path: Path, section: str) -> str:
    with tempfile.NamedTemporaryFile() as out:
        subprocess.run(
            ["objcopy", "-O", "binary", f"--only-section={section}", path, out.name],
            check=True,
        )
        return hashlib.sha256(Path(out.name).read_bytes()).hexdigest()


def loop_listing(path: Path, first: int, last: int) -> list[tuple[int, str]]:
    text = subprocess.run(
        [
            *("objdump", "-d", "--no-show-raw-insn", f"--start-address={first:#x}"),
            *(f"--stop-address={last:#x}", str(path)),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines = re.findall(r"^\s+([0-9a-f]+):\t(.+)$", text, re.M)
    # Drop the long mangled names in front of the offsets.
    return [(int(a, 16), re.sub(r"<.*\+(0x\w+)>", r"<+\1>", i)) for a, i in lines]


def facts(listing: list[tuple[int, str]]) -> dict[str, int]:
    code = [i for _, i in listing if not re.match(r"(data16 |cs )*(nop|xchg +%ax)", i)]
    jumps = [i for i in code if i.startswith("j") and not i.startswith("jmp")]
    return {
        "instructions": len(code),
        "conditional_jumps": len(jumps),
        "indirect_jumps": sum("jmp" in i and "*" in i for i in code),
        "calls": sum(i.startswith("call") for i in code),
        "vector_instructions": sum(bool(re.search(r"%[xyz]mm", i)) for i in code),
    }


def run(extensions: dict[str, Path]) -> dict:
    """Check the hashes, write disassembly.txt, return the counts."""
    for name, expected in (C_HASHES | {"rust": RUST_HASH}).items():
        if sha256(extensions[name]) != expected:
            raise SystemExit(f"{name}: not the binary that was annotated")

    sections = (".text", ".rodata", ".plt")
    same = {
        s: section_hash(extensions["c"], s) == section_hash(extensions["c_o3"], s)
        for s in sections
    }
    if not all(same.values()):
        raise SystemExit("c and c_o3 differ: the notes only describe c")

    out = [
        "Hot loops of the INSTALLED extension modules. Written by disasm.py.",
        "AT&T syntax. Notes on the right were added by hand.",
        "",
        "c and c_o3 have identical .text, .rodata and .plt sections. For this source,",
        "GCC generates the same code for -O2 and -O3, so everything about c is also",
        "true for c_o3. Only the debug information differs, and with it the hash.",
        "",
        "No loop is vectorised, in any of the three: each step loads one character.",
    ]
    result: dict = {"c_and_c_o3_identical_sections": same, "loops": {}}
    for name, loops in (("c", C_LOOPS), ("rust", RUST_LOOPS)):
        out += ["", "=" * 78, f"{name}  sha256 {sha256(extensions[name])}"]
        for title, first, last, notes in loops:
            listing = loop_listing(extensions[name], first, last)
            addresses = {address for address, _ in listing}
            assert notes.keys() <= addresses, (title, notes.keys() - addresses)
            count = facts(listing)
            assert count["vector_instructions"] == 0, title
            result["loops"][f"{name}: {title}"] = count
            out += ["", f"--- {title}", f"    {count}"]
            for address, instruction in listing:
                line = f"  {address:x}: {' '.join(instruction.split())}"
                note = notes.get(address)
                out.append(f"{line:<52}; {note}" if note else line)
    (HERE / "disassembly.txt").write_text("\n".join(out) + "\n")
    return result
