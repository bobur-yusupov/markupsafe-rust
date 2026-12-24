//! Python bindings for the `markupsafe._speedups` extension module.
//!
//! This file only converts between Python and Rust. The escaping itself lives
//! in `escape.rs`, which knows nothing about Python.

use std::borrow::Cow;

use pyo3::exceptions::{PyMemoryError, PyUnicodeEncodeError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyString};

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

    // `to_str` borrows the UTF-8 form that CPython caches inside the object
    // (for ASCII strings that is the string's own buffer).
    let escaped = match s.to_str() {
        Ok(text) => match escape::escape(text).map_err(|_| memory_error(py))? {
            Cow::Borrowed(_) => None,
            // `from_bytes` rather than `PyString::new`: the latter panics if
            // Python is out of memory, this one returns MemoryError.
            Cow::Owned(out) => Some(PyString::from_bytes(py, out.as_bytes())?),
        },
        // A Python str may hold lone surrogates, a Rust &str may not.
        Err(err) if err.is_instance_of::<PyUnicodeEncodeError>(py) => escape_surrogates(&s)?,
        Err(err) => return Err(err),
    };

    Ok(escaped.unwrap_or(s))
}

// Slow path for strings that have no valid UTF-8 form. "surrogatepass" writes
// each surrogate as its own three-byte sequence and reads it back unchanged,
// so nothing is lost and adjacent surrogates are not merged into one character.
// Those bytes are all >= 0x80, so they cannot be mistaken for `& < > ' "`.
//
// Returns `None` if nothing needed escaping.
fn escape_surrogates<'py>(s: &Bound<'py, PyString>) -> PyResult<Option<Bound<'py, PyString>>> {
    let py = s.py();

    // This is `str.encode(s, ...)`, not `s.encode(...)`, so an `encode`
    // overridden in a str subclass is never called.
    //
    // The three strings are created on every call on purpose. PyO3's `intern!`
    // would keep them in statics, which outlive the interpreter that owns the
    // strings: after it is finalised or destroyed they would be dangling.
    let encoded = py
        .get_type::<PyString>()
        .call_method1(
            PyString::from_bytes(py, b"encode")?,
            (
                s,
                PyString::from_bytes(py, b"utf-8")?,
                PyString::from_bytes(py, b"surrogatepass")?,
            ),
        )?
        .cast_into::<PyBytes>()?;

    let escaped = match escape::escape_bytes(encoded.as_bytes()).map_err(|_| memory_error(py))? {
        Cow::Borrowed(_) => return Ok(None),
        Cow::Owned(escaped) => escaped,
    };
    // Each step needs only the previous buffer. Dropping the older ones early,
    // rather than at the end of the function, keeps peak memory down.
    drop(encoded);

    // `new_with` reports MemoryError; `PyBytes::new` would panic.
    let bytes = PyBytes::new_with(py, escaped.len(), |buf| {
        buf.copy_from_slice(&escaped);
        Ok(())
    })?;
    drop(escaped);

    PyString::from_encoded_object(&bytes, Some(c"utf-8"), Some(c"surrogatepass")).map(Some)
}

// Memory has just run out, so this must not allocate on the Rust side, where a
// failure would abort the process. `PyMemoryError::new_err` does allocate.
// Calling the type lets CPython create the exception, and if even that fails,
// CPython reports it as a MemoryError of its own.
fn memory_error(py: Python<'_>) -> PyErr {
    match py.get_type::<PyMemoryError>().call0() {
        Ok(err) => PyErr::from_value(err),
        Err(err) => err,
    }
}

// `gil_used = false` is the counterpart of Py_MOD_GIL_NOT_USED in the C module:
// importing it on a free-threaded build does not turn the GIL back on. That is
// sound because the only shared state is CPython's cached UTF-8 form of a string,
// and CPython synchronises access to that.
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
