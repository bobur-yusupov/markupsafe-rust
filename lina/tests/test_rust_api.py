"""Argument errors, public API behaviour and module initialisation."""

from __future__ import annotations

import collections.abc as cabc
import ctypes
import sys
import typing as t
from pathlib import Path
from types import ModuleType

import pytest
from lina_support import EscapeInner
from lina_support import run_python

import markupsafe
from markupsafe import _native
from markupsafe import Markup


class FakeStr:
    """``isinstance(FakeStr(), str)`` is true, but it is not a ``str``."""

    @property  # type: ignore[misc]
    def __class__(self) -> type:
        return str


NON_STR: dict[str, object] = {
    "none": None,
    "int": 1,
    "bytes": b"<",
    "bytearray": bytearray(b"<"),
    "list": ["<"],
    "fake_str": FakeStr(),
}


@pytest.mark.parametrize("value", NON_STR.values(), ids=NON_STR.keys())
def test_non_str_c_raises_system_error(c_module: ModuleType, value: object) -> None:
    with pytest.raises(SystemError) as info:
        c_module._escape_inner(value)

    assert info.type is SystemError


@pytest.mark.parametrize("value", NON_STR.values(), ids=NON_STR.keys())
def test_non_str_rust_raises_type_error(rust_module: ModuleType, value: object) -> None:
    """Deliberate difference from C, which raises ``SystemError``."""
    with pytest.raises(TypeError) as info:
        rust_module._escape_inner(value)

    assert info.type is TypeError


BAD_CALLS: dict[str, tuple[tuple[str, ...], dict[str, str]]] = {
    "no_args": ((), {}),
    "two_args": (("a", "b"), {}),
    "keyword": ((), {"s": "a"}),
    "extra_keyword": (("a",), {"s": "a"}),
}


@pytest.mark.parametrize(("args", "kwargs"), BAD_CALLS.values(), ids=BAD_CALLS.keys())
def test_wrong_call_signature(
    c_module: ModuleType,
    rust_module: ModuleType,
    args: tuple[str, ...],
    kwargs: dict[str, str],
) -> None:
    for module in (c_module, rust_module):
        with pytest.raises(TypeError) as info:
            module._escape_inner(*args, **kwargs)

        assert info.type is TypeError


class Html:
    def __html__(self) -> str:
        return "<b>safe & sound</b>"


class Text:
    def __str__(self) -> str:
        return "<Text & 'str'>"


class Sub(str):
    pass


class SubStr(str):
    def __str__(self) -> str:
        return "<overridden>"


class MarkupSub(Markup):
    __slots__ = ()


VALUES: list[t.Any] = [
    "",
    "plain",
    '<a href="x">&\'</a>',
    "&amp; already",
    "Grüße <Ä>",
    "Привет & 漢字",
    "😀 < \x00 >",
    "\ud800<\udfff",
    "\ud83d\ude00",
    Sub("plain"),
    Sub("<sub>"),
    SubStr("plain"),
    Markup("<i>safe</i>"),
    Html(),
    Text(),
    None,
    42,
    1.5,
    b"<bytes>",
    ["<", "&"],
]


def _outcome(func: cabc.Callable[[], t.Any]) -> tuple[str, t.Any]:
    try:
        result = func()
    except Exception as e:
        return type(e).__name__, str(e)

    return type(result).__name__, result


def _public_api(value: t.Any) -> list[tuple[str, t.Any]]:
    template = Markup("<p a='&'>%s</p>")
    calls: list[cabc.Callable[[], t.Any]] = [
        lambda: markupsafe.escape(value),
        lambda: markupsafe.escape_silent(value),
        lambda: Markup.escape(value),
        lambda: MarkupSub.escape(value),
        lambda: template % (value,),
        lambda: Markup("%s|%s") % (value, "<&>"),
        lambda: Markup("%(k)s") % {"k": value},
        lambda: Markup("%r") % (value,),
        lambda: Markup("<{0}>").format(value),
        lambda: Markup("{k!r}{k!s}").format(k=value),
        lambda: Markup("{k}").format_map({"k": value}),
        lambda: Markup(", ").join([value, "<", value]),
        lambda: Markup("<x>") + value,
        lambda: value + Markup("<x>"),
        lambda: Markup("a-b").replace("-", value),
        lambda: Markup("a").center(5, value),
    ]
    return [_outcome(call) for call in calls]


def test_public_api_matches_across_backends(
    monkeypatch: pytest.MonkeyPatch,
    c_module: ModuleType,
    rust_module: ModuleType,
) -> None:
    backends: dict[str, EscapeInner] = {
        "c": c_module._escape_inner,
        "rust": rust_module._escape_inner,
        "native": _native._escape_inner,
    }
    results: dict[str, list[list[tuple[str, t.Any]]]] = {}

    for name, func in backends.items():
        calls = 0

        def spy(s: str, /, func: EscapeInner = func) -> str:
            nonlocal calls
            calls += 1
            return func(s)

        monkeypatch.setattr(markupsafe, "_escape_inner", spy)
        results[name] = [_public_api(value) for value in VALUES]
        # Guard against a comparison that never reaches the backend.
        assert calls > len(VALUES), name

    for index, value in enumerate(VALUES):
        assert results["rust"][index] == results["c"][index], ascii(value)
        assert results["native"][index] == results["c"][index], ascii(value)


def test_codecs_are_not_used(tmp_path: Path) -> None:
    """Codecs and their error handlers can be replaced at run time. That must
    not change the result.
    """
    code = """
import codecs
from markupsafe._speedups import _escape_inner as f

def handler(error):
    return ("?", error.end)

for name in ("strict", "surrogatepass", "surrogateescape"):
    codecs.register_error(name, handler)

assert f("\\ud800<") == "\\ud800&lt;"
assert f("\\xe9\\udfff") == "\\xe9\\udfff"
print("ok")
"""
    assert run_python(code, tmp_path) == "ok"


def test_names_match_c(c_module: ModuleType, rust_module: ModuleType) -> None:
    assert rust_module.__name__ == c_module.__name__
    c_func, rust_func = c_module._escape_inner, rust_module._escape_inner

    for attr in ("__name__", "__qualname__", "__module__"):
        assert getattr(rust_func, attr) == getattr(c_func, attr), attr


def test_reimport_creates_new_module(tmp_path: Path) -> None:
    code = """
import sys
import markupsafe
from markupsafe import _speedups as old

for name in [k for k in sys.modules if k.startswith("markupsafe")]:
    del sys.modules[name]

import markupsafe._speedups as new
import markupsafe

assert new is not old
assert new.__dict__ is not old.__dict__
assert new._escape_inner is not old._escape_inner
assert markupsafe._escape_inner is new._escape_inner
assert new._escape_inner("<") == old._escape_inner("<") == "&lt;"
print("ok")
"""
    assert run_python(code, tmp_path) == "ok"


needs_interpreters = pytest.mark.skipif(
    sys.version_info < (3, 14), reason="concurrent.interpreters needs Python 3.14"
)


@needs_interpreters
def test_c_loads_in_subinterpreter(c_module: ModuleType, tmp_path: Path) -> None:
    code = """
import sys
from concurrent import interpreters

interp = interpreters.create()
interp.exec(f'''
import importlib.machinery, importlib.util

name = "markupsafe._speedups"
loader = importlib.machinery.ExtensionFileLoader(name, {sys.argv[1]!r})
spec = importlib.util.spec_from_file_location(name, {sys.argv[1]!r}, loader=loader)
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)
assert module._escape_inner("<") == "&lt;"
print("loaded", flush=True)
''')
interp.close()
"""
    assert c_module.__file__ is not None
    assert run_python(code, tmp_path, c_module.__file__) == "loaded"


@needs_interpreters
def test_rust_subinterpreter_falls_back_to_native(tmp_path: Path) -> None:
    """Known difference: the C extension supports isolated subinterpreters,
    PyO3 does not yet. This pins the current behaviour.
    """
    code = """
from concurrent import interpreters

import markupsafe._speedups

interp = interpreters.create()
interp.exec('''
try:
    import markupsafe._speedups
except ImportError:
    print("ImportError", flush=True)
else:
    print("loaded", flush=True)

import markupsafe
assert str(markupsafe.escape("<")) == "&lt;"
print(markupsafe._escape_inner.__module__, flush=True)
''')
interp.close()
"""
    output = run_python(code, tmp_path).split()
    assert output == ["ImportError", "markupsafe._native"]


@needs_interpreters
def test_rust_loads_in_legacy_subinterpreter(tmp_path: Path) -> None:
    """Only isolated subinterpreters reject the extension. Legacy ones, which
    share the main GIL, load it.
    """
    code = """
import _interpreters
import markupsafe._speedups

interp = _interpreters.create("legacy")
error = _interpreters.run_string(interp, '''
import markupsafe
assert markupsafe._escape_inner("<") == "&lt;"
assert markupsafe._escape_inner("\\\\ud800<") == "\\\\ud800&lt;"
print(markupsafe._escape_inner.__module__, flush=True)
''')
assert error is None, error
_interpreters.destroy(interp)
"""
    assert run_python(code, tmp_path) == "markupsafe._speedups"


def test_docstring_matches_c(c_module: ModuleType, rust_module: ModuleType) -> None:
    assert rust_module._escape_inner.__doc__ == c_module._escape_inner.__doc__


def _module_slots(module: ModuleType) -> dict[int, int | None]:
    """The slots in the module definition compiled into the extension."""
    get_def = ctypes.pythonapi.PyModule_GetDef
    get_def.argtypes = [ctypes.py_object]
    get_def.restype = ctypes.c_void_p
    # PyModuleDef: the object header and three words of m_base, then m_name,
    # m_doc, m_size, m_methods and m_slots.
    word = ctypes.sizeof(ctypes.c_void_p)
    offset = object.__basicsize__ + 7 * word
    address = ctypes.c_void_p.from_address(get_def(module) + offset).value
    assert address is not None
    slots: dict[int, int | None] = {}

    while slot := ctypes.c_int.from_address(address).value:
        slots[slot] = ctypes.c_void_p.from_address(address + word).value
        address += 2 * word

    return slots


@pytest.mark.skipif(
    not (3, 13) <= sys.version_info < (3, 15),
    reason="Py_mod_gil needs Python 3.13, and 3.15 changes the slot layout",
)
def test_gil_declaration_matches_c(
    c_module: ModuleType, rust_module: ModuleType
) -> None:
    """Importing either extension must not enable the GIL on a free-threaded
    build. The declaration can be checked on any build.
    """
    py_mod_gil = 4
    not_used = 1
    assert _module_slots(c_module)[py_mod_gil] == not_used
    assert _module_slots(rust_module)[py_mod_gil] == not_used
