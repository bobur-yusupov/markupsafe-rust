//! The `markupsafe._speedups` extension module.
//!
//! `binding.rs` needs CPython's string storage, which PyPy and GraalPy do not
//! have. There, importing the extension fails, and `markupsafe` uses its pure
//! Python implementation instead.

#[cfg(not(any(PyPy, GraalPy)))]
mod binding;
#[cfg(not(any(PyPy, GraalPy)))]
mod escape;

#[cfg(any(PyPy, GraalPy))]
#[pyo3::pymodule]
fn _speedups(_: &pyo3::Bound<'_, pyo3::types::PyModule>) -> pyo3::PyResult<()> {
    Err(pyo3::exceptions::PyImportError::new_err(
        "markupsafe._speedups is only available on CPython",
    ))
}
