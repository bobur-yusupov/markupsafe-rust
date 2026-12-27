"""PEP 517 build backend of MarkupSafe.

Maturin builds the Rust extension. If that is not possible, Flit builds a pure
Python wheel instead, which works the same but is slower. Flit also builds the
source distribution, so that it does not need Rust.

``MARKUPSAFE_SPEEDUPS`` selects what happens:

-   ``auto``, the default, tries the extension and falls back to pure Python.
-   ``require`` fails if the extension cannot be built. This is the default in
    cibuildwheel.
-   ``off`` always builds pure Python.

There are no ``prepare_metadata`` hooks on purpose. Whether the extension can be
built is only known after trying, and the metadata must match the wheel.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import typing as t
from pathlib import Path

from flit_core import buildapi as flit

Settings = t.Mapping[str, t.Any] | None

MATURIN = "maturin>=1.9,<2.0"

build_sdist = flit.build_sdist


def _mode() -> str:
    default = "require" if os.environ.get("CIBUILDWHEEL") == "1" else "auto"
    mode = os.environ.get("MARKUPSAFE_SPEEDUPS") or default

    if mode not in {"auto", "require", "off"}:
        raise ValueError(
            f"MARKUPSAFE_SPEEDUPS must be 'auto', 'require' or 'off', not {mode!r}"
        )

    return mode


def _supported() -> bool:
    # The extension reads CPython's string storage, which other implementations
    # do not have. PyO3 decodes it by hand before Python 3.14, and that has not
    # been tested on big-endian machines.
    return sys.implementation.name == "cpython" and sys.byteorder == "little"


def _show_message(*lines: str) -> None:
    print("=" * 74, *lines, "=" * 74, sep="\n", file=sys.stderr, flush=True)


def get_requires_for_build_wheel(config_settings: Settings = None) -> list[str]:
    mode = _mode()

    if mode == "off" or not _supported():
        return []

    # Without this check, Maturin would download a Rust toolchain.
    if mode == "auto" and shutil.which("cargo") is None:
        return []

    return [MATURIN]


get_requires_for_build_editable = get_requires_for_build_wheel


def _build_rust(hook: str, *args: t.Any) -> str:
    if shutil.which("cargo") is None:
        raise RuntimeError("Cargo, the Rust package manager, was not found.")

    import maturin

    try:
        return t.cast(str, getattr(maturin, hook)(*args))
    except SystemExit as e:
        # This is how Maturin reports a failed build.
        raise RuntimeError("Maturin could not build the extension.") from e


def _build_pure(hook: str, wheel_directory: str) -> str:
    if hook == "build_editable":
        return flit.build_editable(wheel_directory)

    # Flit packs every file of the package. Leave out extensions that a
    # development install has put there.
    project = Path.cwd()
    output = Path(wheel_directory).resolve()

    with tempfile.TemporaryDirectory() as tmp:
        for name in ("pyproject.toml", "README.md", "LICENSE.txt"):
            shutil.copy2(project / name, tmp)

        shutil.copytree(
            project / "src",
            Path(tmp, "src"),
            ignore=shutil.ignore_patterns("*.so", "*.pyd"),
        )
        os.chdir(tmp)

        try:
            return flit.build_wheel(str(output))
        finally:
            os.chdir(project)


def _build(hook: str, wheel_directory: str, config_settings: Settings) -> str:
    mode = _mode()

    if mode == "off":
        return _build_pure(hook, wheel_directory)

    if not _supported():
        wheel = _build_pure(hook, wheel_directory)
        _show_message(
            "WARNING: The Rust extension does not support this Python platform,"
            " speedups are not enabled.",
            "Plain-Python build succeeded.",
        )
        return wheel

    try:
        return _build_rust(hook, wheel_directory, config_settings)
    except Exception as e:
        if mode == "require":
            raise

        wheel = _build_pure(hook, wheel_directory)
        _show_message(
            "WARNING: The Rust extension could not be compiled, speedups are not"
            " enabled.",
            f"Reason: {e} More information, if any, is above.",
            "Plain-Python build succeeded.",
        )
        return wheel


def build_wheel(
    wheel_directory: str,
    config_settings: Settings = None,
    metadata_directory: str | None = None,
) -> str:
    return _build("build_wheel", wheel_directory, config_settings)


def build_editable(
    wheel_directory: str,
    config_settings: Settings = None,
    metadata_directory: str | None = None,
) -> str:
    return _build("build_editable", wheel_directory, config_settings)
