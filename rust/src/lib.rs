//! Python bindings for the `markupsafe._speedups` extension module.
//!
//! This file reads and creates Python strings and contains all `unsafe` code.
//! The escaping itself lives in `escape.rs`, which knows nothing about Python.
//!
//! CPython stores a string as an array with 1, 2 or 4 bytes per character. Like
//! the C implementation, this works on those arrays directly. Converting to a
//! Rust `str` and back would be simpler, but it is slow for non-ASCII text, and
//! a Rust `str` cannot hold lone surrogates.

use std::mem::MaybeUninit;
use std::slice;

use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::PyString;
use pyo3::types::string::PyStringData;

mod escape;

// These are `//` comments on purpose: PyO3 turns `///` into the Python
// `__doc__`, and the C function has none.
//
// Taking `Bound<PyString>` makes PyO3 check the argument with PyUnicode_Check
// (the real type, not `__class__`) and raise TypeError for anything else.
// `Bound` is an owned reference, like a `PyObject *` that decrefs on drop, so
// returning `s` hands back the very same object: no copy, subclass kept.
#[pyfunction]
#[pyo3(signature = (s, /))]
fn _escape_inner(s: Bound<'_, PyString>) -> PyResult<Bound<'_, PyString>> {
    let py = s.py();

    // SAFETY: the characters are borrowed from `s`, which keeps them alive and
    // is not used in any other way meanwhile. Nothing modifies them: a `str` is
    // immutable, and CPython's in-place concatenation only applies to strings
    // without a second reference. This does not depend on the GIL.
    //
    // Before Python 3.14, PyO3 finds the characters by decoding a C bitfield
    // itself. It requires that this is tested on every platform and Python version
    // the extension is distributed for.
    //
    // `escape_text` gets the text of a Python string, as it requires.
    let escaped = unsafe {
        match s.data()? {
            PyStringData::Ucs1(text) => escape_text(py, text)?,
            PyStringData::Ucs2(text) => escape_text(py, text)?,
            PyStringData::Ucs4(text) => escape_text(py, text)?,
        }
    };

    Ok(escaped.unwrap_or(s))
}

/// A character width in which CPython stores strings.
///
/// # Safety
///
/// For the text of any Python string of this width, the result of `max_char` must
/// - make `PyUnicode_New` create a string of the same width,
/// - be at least as large as every character, and
/// - be below 0x80 if, and only if, all characters are ASCII.
unsafe trait Storage: escape::Unit {
    /// The upper limit CPython wants to know for a string with these characters.
    ///
    /// Escaping only adds ASCII, so input and output have the same limit.
    fn max_char(text: &[Self]) -> ffi::Py_UCS4;
}

// SAFETY: strings with a limit up to 0xFF use one byte per character. ASCII
// strings are a separate kind of object, so the two are told apart here.
unsafe impl Storage for u8 {
    fn max_char(text: &[u8]) -> ffi::Py_UCS4 {
        if text.is_ascii() { 0x7F } else { 0xFF }
    }
}

// SAFETY: strings with a limit from 0x100 to 0xFFFF use two bytes. CPython only
// uses this width for text that has a character above 0xFF.
unsafe impl Storage for u16 {
    fn max_char(_: &[u16]) -> ffi::Py_UCS4 {
        0xFFFF
    }
}

// SAFETY: strings with a limit from 0x10000 to 0x10FFFF use four bytes. CPython
// only uses this width for text that has a character above 0xFFFF.
unsafe impl Storage for u32 {
    fn max_char(_: &[u32]) -> ffi::Py_UCS4 {
        0x10FFFF
    }
}

/// Creates the escaped string, or returns `None` if nothing needs escaping.
///
/// # Safety
///
/// `text` must be the text of a Python string. Other values could be invalid
/// characters or be stored in a wider type than CPython would choose.
unsafe fn escape_text<'py, T: Storage>(
    py: Python<'py>,
    text: &[T],
) -> PyResult<Option<Bound<'py, PyString>>> {
    let extra = escape::extra_len(text);
    if extra == 0 {
        return Ok(None);
    }
    let len = text.len().saturating_add(extra);
    // `PyUnicode_New` raises MemoryError for every length that is too large.
    let size = ffi::Py_ssize_t::try_from(len).unwrap_or(ffi::Py_ssize_t::MAX);

    // SAFETY: the size is not negative, and the result is a new reference to a
    // `str`, or null with an exception set.
    let output = unsafe {
        Bound::from_owned_ptr_or_err(py, ffi::PyUnicode_New(size, T::max_char(text)))?
            .cast_into_unchecked::<PyString>()
    };
    // SAFETY: the new string has room for `len` characters of type `T` (see
    // `Storage`). They are uninitialised, which `MaybeUninit` allows. `len` is
    // not 0, so this is a new object and not the shared empty string. Nobody else
    // has a reference to it, so this is the only access to its characters.
    let buffer = unsafe {
        let data = ffi::PyUnicode_DATA(output.as_ptr());
        slice::from_raw_parts_mut(data.cast::<MaybeUninit<T>>(), len)
    };

    // Python code must never see uninitialised characters. `escape_into` promises
    // that as many as it returns are initialised, without gaps. If the number is
    // wrong, or it panics, the string is freed and never leaves this function.
    let written = escape::escape_into(text, buffer);
    assert_eq!(written, len, "escaped text has the wrong length");

    Ok(Some(output))
}

// `gil_used = false` is the counterpart of Py_MOD_GIL_NOT_USED in the C module:
// importing it on a free-threaded build does not turn the GIL back on. That is
// sound because the module has no state of its own, inputs are immutable, and
// each result is private to its call until it is returned.
#[pymodule(gil_used = false)]
fn _speedups(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(_escape_inner, m)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use pyo3::exceptions::PyTypeError;
    use pyo3::types::PyDict;

    // `cargo test` builds a normal executable, so it has to start the
    // interpreter itself. Each case is a Python expression that must be true.
    fn check(expr: &std::ffi::CStr) {
        Python::initialize();
        Python::attach(|py| {
            let globals = PyDict::new(py);
            let func = wrap_pyfunction!(_escape_inner, py).unwrap();
            globals.set_item("f", func).unwrap();
            let result = py.eval(expr, Some(&globals), None).unwrap();
            assert!(result.is_truthy().unwrap(), "{expr:?}");
        });
    }

    #[test]
    fn escapes() {
        check(c"f('<ä&😀>') == '&lt;ä&amp;😀&gt;'");
    }

    // `==` does not notice a wrong ASCII flag, but the object size and `isascii`
    // depend on it.
    #[test]
    fn result_has_the_storage_of_the_input() {
        check(
            c"all(f(c + '<').__sizeof__() == (c + '&lt;').__sizeof__() for c in 'aä中😀\\ud800')",
        );
        check(c"[f(c + '<').isascii() for c in 'aä中😀'] == [True, False, False, False]");
    }

    #[test]
    fn unchanged_input_is_the_same_object() {
        check(c"all(f(s) is s for s in ['', 'plain', 'ä😀', '\\ud800'])");
    }

    #[test]
    fn surrogates_are_preserved() {
        check(c"f('\\ud83d\\ude00<\\udfff') == '\\ud83d\\ude00&lt;\\udfff'");
        check(c"len(f('\\ud83d\\ude00<')) == 6");
    }

    #[test]
    fn non_str_is_a_type_error() {
        Python::initialize();
        Python::attach(|py| {
            let func = wrap_pyfunction!(_escape_inner, py).unwrap();
            let err = func.call1((1,)).unwrap_err();
            assert!(err.is_instance_of::<PyTypeError>(py));
        });
    }
}
