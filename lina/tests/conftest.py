"""Fixtures giving the reference C backend and the installed Rust backend."""

from __future__ import annotations

import importlib
import os
import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from types import ModuleType

import pytest

# Keeps the assertions in this helper module active under "python -O", and
# gives them detailed messages. It must come before the first import.
pytest.register_assert_rewrite("lina_support")

from lina_support import load_extension  # noqa: E402


def _c_source() -> Path:
    override = os.environ.get("LINA_C_SOURCE")

    if override:
        return Path(override).resolve()

    return Path(__file__).resolve().parents[2] / "src" / "markupsafe" / "_speedups.c"


@pytest.fixture(scope="session")
def c_module(tmp_path_factory: pytest.TempPathFactory) -> ModuleType:
    """Compile the repository's C extension into a temporary directory and
    load it. A missing compiler or source is a failure, never a skip.
    """
    source = _c_source()

    if not source.is_file():
        pytest.fail(f"C reference source not found: {source}")

    compiler = shlex.split(os.environ.get("CC") or "cc")

    if shutil.which(compiler[0]) is None:
        pytest.fail(f"C compiler not found: {compiler[0]}")

    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    output = tmp_path_factory.mktemp("c_speedups") / f"_speedups{suffix}"
    paths = sysconfig.get_paths()
    includes = dict.fromkeys((paths["include"], paths["platinclude"]))
    command = [*compiler, "-shared", "-fPIC", "-O2"]

    if sys.platform == "darwin":
        command += ["-undefined", "dynamic_lookup"]

    command += [f"-I{path}" for path in includes]
    command += [str(source), "-o", str(output)]
    proc = subprocess.run(command, capture_output=True, text=True)

    if proc.returncode != 0:
        pytest.fail(f"Compiling the C reference failed:\n{proc.stderr}")

    return load_extension(str(output))


@pytest.fixture(scope="session")
def rust_module() -> ModuleType:
    """The installed extension. An import error propagates and fails the
    test, so the pure Python fallback can never stand in for it.
    """
    return importlib.import_module("markupsafe._speedups")
