"""Turn file offsets into function names, without guessing.

The system's Python and libc are stripped: only exported functions have names.
Taking the nearest exported symbol below an address would be wrong for every
internal function. So a name is used only if the address is inside the size of
that symbol. Otherwise the function is identified by its bounds, which the
unwind table (.eh_frame) of a stripped file still has, and shown as an address.
"""

from __future__ import annotations

import re
import subprocess
from bisect import bisect_right
from functools import cache


def _run(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    # readelf exits with 1 for libc although it prints the whole table.
    if done.returncode and not done.stdout:
        raise RuntimeError(f"{command} failed: {done.stderr}")
    return done.stdout


class Binary:
    def __init__(self, path: str) -> None:
        self.segments = [  # file offset, address, size in the file
            tuple(int(x, 16) for x in match)
            for match in re.findall(
                r"^\s+LOAD\s+(0x\w+) (0x\w+) 0x\w+ (0x\w+)",
                _run("readelf", "-lW", path),
                re.M,
            )
        ]
        self.plt = [
            (int(start, 16), int(start, 16) + int(size, 16))
            for start, size in re.findall(
                r"\.plt\S*\s+PROGBITS\s+(\w+) \w+ (\w+)", _run("readelf", "-SW", path)
            )
        ]
        names: dict[int, tuple[int, str]] = {}
        for table in ([], ["-D"]):
            listing = _run("nm", "-C", "-S", "--defined-only", *table, path)
            for match in re.finditer(r"^(\w+) (\w+) [tTwWiu] (.+)$", listing, re.M):
                start, size, name = match.groups()
                names.setdefault(
                    int(start, 16), (int(start, 16) + int(size, 16), name.split("@")[0])
                )
        self.named = sorted((a, b, name) for a, (b, name) in names.items())
        frames = _run("readelf", "--debug-dump=frames", path)
        self.frames = sorted(
            (int(a, 16), int(b, 16), "")
            for a, b in re.findall(r"FDE .*pc=(\w+)\.\.(\w+)", frames)
        )

    def address(self, offset: int) -> int:
        for start, address, size in self.segments:
            if start <= offset < start + size:
                return offset - start + address
        raise ValueError(f"offset {offset:#x} is in no segment")

    @staticmethod
    def _find(table: list[tuple[int, int, str]], address: int):
        index = bisect_right(table, (address, float("inf"), "")) - 1
        if index >= 0 and table[index][0] <= address < table[index][1]:
            return table[index]
        return None

    def function(self, address: int) -> tuple[int | None, str]:
        """Start address and name."""
        if any(first <= address < last for first, last in self.plt):
            return None, "(PLT stubs)"
        if found := self._find(self.named, address):
            return found[0], found[2]
        if found := self._find(self.frames, address):
            return found[0], f"(no symbol, function at {found[0]:#x})"
        return None, "(unknown)"


@cache
def binary(path: str) -> Binary:
    return Binary(path)
