"""Shared helpers for the C/Rust compatibility suite."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import typing as t
from pathlib import Path
from types import ModuleType

EscapeInner = t.Callable[[str], str]

MODULE_NAME = "markupsafe._speedups"
SPECIALS = "&<>'\""

_TABLE = str.maketrans(
    {"&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&#34;"}
)


def model(s: str) -> str:
    """Independent expected value. Unbound ``str`` methods ignore any
    overrides on subclasses and always return an exact ``str``.
    """
    return str.translate(s, _TABLE)


def is_changed(s: str) -> bool:
    return any(str.__contains__(s, c) for c in SPECIALS)


def short(s: str) -> str:
    """ASCII-only, bounded representation for failure messages."""
    text = str.__str__(s)

    if len(text) <= 400:
        return ascii(text)

    return f"{ascii(text[:200])}...{ascii(text[-200:])} (len {len(text)})"


def check_same(c_func: EscapeInner, rust_func: EscapeInner, s: str) -> bool:
    """Assert that both backends agree with each other and with the model on
    value, exact type, storage and identity with the input. Return whether the
    input needed escaping.

    Comparisons are stored in booleans first so that pytest does not try to
    diff very large strings.
    """
    changed = is_changed(s)
    expected = model(s)
    expected_type = str if changed else type(s)
    storage = []

    for name, func in (("C", c_func), ("Rust", rust_func)):
        result = func(s)
        same_value = str.__eq__(result, expected)
        assert same_value, f"{name} value differs for {short(s)}: {short(result)}"
        assert type(result) is expected_type, (
            f"{name} returned {type(result).__name__}, expected "
            f"{expected_type.__name__} for {short(s)}"
        )
        identical = result is s
        assert identical is not changed, (
            f"{name} identity with input is {identical} for {short(s)}"
        )
        # ``==`` does not notice a wrong ASCII flag. The size, which also shows
        # the width, and ``isascii`` do.
        storage.append((str.__sizeof__(result), str.isascii(result)))

    assert storage[0] == storage[1], f"storage differs for {short(s)}: {storage}"
    return changed


def load_extension(path: str) -> ModuleType:
    """Load an extension module from ``path`` under the real module name
    without leaving it in ``sys.modules``.
    """
    loader = importlib.machinery.ExtensionFileLoader(MODULE_NAME, path)
    spec = importlib.util.spec_from_file_location(MODULE_NAME, path, loader=loader)
    assert spec is not None
    previous = sys.modules.pop(MODULE_NAME, None)

    try:
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    finally:
        sys.modules.pop(MODULE_NAME, None)

        if previous is not None:
            sys.modules[MODULE_NAME] = previous

    return module


def run_python(code: str, cwd: Path, *args: str) -> str:
    """Run ``code`` in a fresh interpreter, so that other test suites which
    rebind the backend or edit ``sys.modules`` cannot affect the result.
    """
    # The code relies on assert statements.
    env = {k: v for k, v in os.environ.items() if k != "PYTHONOPTIMIZE"}
    proc = subprocess.run(
        [sys.executable, "-W", "error", "-c", code, *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
