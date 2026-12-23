"""Prove that the two backends under comparison are what they claim to be."""

from __future__ import annotations

import os
from pathlib import Path
from types import ModuleType

import pytest
from lina_support import run_python

import markupsafe
from markupsafe import _native

# Name of the module that owns PyO3's PanicException. It is a string literal
# compiled into every PyO3 extension, so it survives symbol stripping.
PYO3_MARKER = b"pyo3_runtime"


def _file(module: ModuleType) -> Path:
    assert module.__file__ is not None
    return Path(module.__file__).resolve()


def test_c_module_comes_from_temp_dir(
    c_module: ModuleType, tmp_path_factory: pytest.TempPathFactory
) -> None:
    base = tmp_path_factory.getbasetemp().resolve()
    assert _file(c_module).is_relative_to(base)


def test_rust_module_comes_from_installed_markupsafe(
    rust_module: ModuleType,
) -> None:
    assert markupsafe.__file__ is not None
    assert _file(rust_module).parent == Path(markupsafe.__file__).resolve().parent


def test_binaries_are_different_files(
    c_module: ModuleType, rust_module: ModuleType
) -> None:
    assert c_module is not rust_module
    assert not os.path.samefile(_file(c_module), _file(rust_module))
    assert c_module._escape_inner is not rust_module._escape_inner


def test_rust_binary_has_pyo3_marker(rust_module: ModuleType) -> None:
    assert PYO3_MARKER in _file(rust_module).read_bytes()


def test_c_binary_has_no_pyo3_marker(c_module: ModuleType) -> None:
    assert PYO3_MARKER not in _file(c_module).read_bytes()


def test_rust_function_is_not_native(rust_module: ModuleType) -> None:
    assert rust_module._escape_inner is not _native._escape_inner


def test_package_binds_extension_function(tmp_path: Path) -> None:
    code = """
import inspect
import markupsafe
from markupsafe import _native, _speedups

assert markupsafe._escape_inner is _speedups._escape_inner
assert markupsafe._escape_inner is not _native._escape_inner
assert inspect.isbuiltin(markupsafe._escape_inner)
print(markupsafe._escape_inner.__module__)
"""
    assert run_python(code, tmp_path) == "markupsafe._speedups"


def test_stub_add_is_gone(rust_module: ModuleType) -> None:
    assert not hasattr(rust_module, "add")
    assert hasattr(rust_module, "_escape_inner")
