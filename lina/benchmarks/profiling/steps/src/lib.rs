//! Times the steps of `_escape_inner` one by one.
//!
//! Every function runs one step `loops` times and returns seconds in total.
//! Dropping the step's result is included, as it is in the whole call.
//!
//! `escape.rs` is the production file itself, not a copy. Its scan pass is
//! private, so it is timed from outside: `escape` scans, then asks for memory.
//! If that is refused, it returns, and only the scan has happened. The same
//! trick works on the installed C module, by refusing memory to CPython.

use std::alloc::{GlobalAlloc, Layout, System};
use std::borrow::Cow;
use std::ffi::c_void;
use std::hint::black_box;
use std::ptr::null_mut;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::Relaxed};
use std::time::Instant;

use pyo3::exceptions::{PyMemoryError, PyRuntimeError, PyUnicodeEncodeError, PyValueError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyString};

#[path = "../../../../../rust/src/escape.rs"]
mod escape;

// --- Refusing memory to Rust ------------------------------------------------

struct Refusable;

static REFUSE_RUST: AtomicBool = AtomicBool::new(false);

unsafe impl GlobalAlloc for Refusable {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if REFUSE_RUST.load(Relaxed) {
            return null_mut();
        }
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        unsafe { System.realloc(ptr, layout, size) }
    }
}

#[global_allocator]
static ALLOCATOR: Refusable = Refusable;

// --- Refusing memory to CPython ---------------------------------------------

static REFUSED: AtomicUsize = AtomicUsize::new(0);

/// CPython's own object allocator, plus the size from which to refuse.
struct Hook {
    original: ffi::PyMemAllocatorEx,
    refuse_from: usize,
}

extern "C" fn hook_malloc(ctx: *mut c_void, size: usize) -> *mut c_void {
    let hook = unsafe { &*ctx.cast::<Hook>() };
    if size >= hook.refuse_from {
        REFUSED.fetch_add(1, Relaxed);
        return null_mut();
    }
    (hook.original.malloc.unwrap())(hook.original.ctx, size)
}

extern "C" fn hook_calloc(ctx: *mut c_void, count: usize, size: usize) -> *mut c_void {
    let original = unsafe { &(*ctx.cast::<Hook>()).original };
    (original.calloc.unwrap())(original.ctx, count, size)
}

extern "C" fn hook_realloc(ctx: *mut c_void, ptr: *mut c_void, size: usize) -> *mut c_void {
    let original = unsafe { &(*ctx.cast::<Hook>()).original };
    (original.realloc.unwrap())(original.ctx, ptr, size)
}

extern "C" fn hook_free(ctx: *mut c_void, ptr: *mut c_void) {
    let original = unsafe { &(*ctx.cast::<Hook>()).original };
    (original.free.unwrap())(original.ctx, ptr)
}

// --- Steps ------------------------------------------------------------------

fn timed(loops: usize, mut step: impl FnMut()) -> f64 {
    let start = Instant::now();
    for _ in 0..loops {
        step();
    }
    start.elapsed().as_secs_f64()
}

fn utf8(data: &[u8]) -> PyResult<&str> {
    std::str::from_utf8(data).map_err(|_| PyValueError::new_err("not UTF-8"))
}

/// The whole call `f(s)`, for each of `items`.
#[pyfunction]
fn call(f: Bound<'_, PyAny>, items: Vec<Bound<'_, PyString>>, loops: usize) -> PyResult<f64> {
    let mut error = None;
    let time = timed(loops, || {
        for s in &items {
            match f.call1((s,)) {
                Ok(result) => drop(black_box(result)),
                Err(err) => error = Some(err),
            }
        }
    });
    error.map_or(Ok(time), Err)
}

/// `f(s)` where CPython refuses to allocate `refuse_from` bytes or more. The
/// result is only valid if each call failed at exactly one allocation.
#[pyfunction]
fn call_refused(
    f: Bound<'_, PyAny>,
    s: Bound<'_, PyString>,
    refuse_from: usize,
    loops: usize,
) -> PyResult<f64> {
    let py = s.py();
    let domain = ffi::PyMemAllocatorDomain::PYMEM_DOMAIN_OBJ;
    let mut hook = Hook {
        original: ffi::PyMemAllocatorEx {
            ctx: null_mut(),
            malloc: None,
            calloc: None,
            realloc: None,
            free: None,
        },
        refuse_from,
    };
    unsafe { ffi::PyMem_GetAllocator(domain, &mut hook.original) };
    let mut replacement = ffi::PyMemAllocatorEx {
        ctx: (&raw mut hook).cast(),
        malloc: Some(hook_malloc),
        calloc: Some(hook_calloc),
        realloc: Some(hook_realloc),
        free: Some(hook_free),
    };

    let mut failures = 0;
    REFUSED.store(0, Relaxed);
    unsafe { ffi::PyMem_SetAllocator(domain, &mut replacement) };
    let time = timed(loops, || {
        if let Err(err) = f.call1((&s,)) {
            failures += usize::from(err.is_instance_of::<PyMemoryError>(py));
        }
    });
    unsafe { ffi::PyMem_SetAllocator(domain, &mut hook.original) };

    let refused = REFUSED.load(Relaxed);
    if failures != loops || refused != loops {
        return Err(PyRuntimeError::new_err(format!(
            "{loops} calls, {failures} MemoryErrors, {refused} refused allocations"
        )));
    }
    Ok(time)
}

/// Getting the UTF-8 form, or finding out that there is none. Includes the test
/// for UnicodeEncodeError, as in the production code.
#[pyfunction]
fn to_str(items: Vec<Bound<'_, PyString>>, loops: usize) -> f64 {
    timed(loops, || {
        for s in &items {
            match black_box(s).to_str() {
                Ok(text) => _ = black_box(text),
                Err(err) => _ = black_box(err.is_instance_of::<PyUnicodeEncodeError>(s.py())),
            }
        }
    })
}

/// The first pass of `escape`: all of it if nothing needs escaping, otherwise
/// up to the refused allocation. `text` selects `escape` or `escape_bytes`.
#[pyfunction]
fn scan(data: &[u8], text: bool, loops: usize) -> PyResult<f64> {
    let mut allocated = false;
    let time = if text {
        let data = utf8(data)?;
        REFUSE_RUST.store(true, Relaxed);
        timed(loops, || {
            allocated |= matches!(
                black_box(escape::escape(black_box(data))),
                Ok(Cow::Owned(_))
            );
        })
    } else {
        REFUSE_RUST.store(true, Relaxed);
        timed(loops, || {
            let result = black_box(escape::escape_bytes(black_box(data)));
            allocated |= matches!(result, Ok(Cow::Owned(_)));
        })
    };
    REFUSE_RUST.store(false, Relaxed);
    if allocated {
        return Err(PyRuntimeError::new_err("the allocation was not refused"));
    }
    Ok(time)
}

/// Both passes and the allocation of the output, which is freed again.
#[pyfunction]
fn escape_all(data: &[u8], text: bool, loops: usize) -> PyResult<f64> {
    if text {
        let data = utf8(data)?;
        Ok(timed(loops, || {
            drop(black_box(escape::escape(black_box(data))))
        }))
    } else {
        Ok(timed(loops, || {
            drop(black_box(escape::escape_bytes(black_box(data))))
        }))
    }
}

/// Allocating and freeing `size` bytes on the Rust side, without touching them.
#[pyfunction]
fn rust_alloc(size: usize, loops: usize) -> f64 {
    timed(loops, || {
        let mut buffer: Vec<u8> = Vec::new();
        _ = black_box(buffer.try_reserve_exact(black_box(size)));
        drop(black_box(buffer));
    })
}

/// Creating the result from UTF-8: validating, decoding, allocating, copying.
#[pyfunction]
fn new_str(py: Python<'_>, data: &[u8], loops: usize) -> f64 {
    timed(loops, || {
        drop(black_box(PyString::from_bytes(py, black_box(data))));
    })
}

/// Allocating and freeing an uninitialised `str`, as the C module does.
#[pyfunction]
fn new_unicode(py: Python<'_>, length: isize, max_char: u32, loops: usize) -> f64 {
    timed(loops, || unsafe {
        let ptr = ffi::PyUnicode_New(black_box(length), black_box(max_char));
        drop(black_box(Bound::from_owned_ptr_or_opt(py, ptr)));
    })
}

/// Only for scale: one memcpy of the data into memory that is already mapped.
#[pyfunction]
fn copy(data: &[u8], loops: usize) -> f64 {
    let mut target = data.to_vec();
    timed(loops, || {
        target.copy_from_slice(black_box(data));
        black_box(&mut target);
    })
}

/// Surrogates: `str.encode(s, "utf-8", "surrogatepass")` as in lib.rs.
#[pyfunction]
fn encode(s: Bound<'_, PyString>, loops: usize) -> PyResult<f64> {
    let py = s.py();
    let mut error = None;
    let once = || -> PyResult<()> {
        let encoded = py
            .get_type::<PyString>()
            .call_method1(
                PyString::from_bytes(py, b"encode")?,
                (
                    &s,
                    PyString::from_bytes(py, b"utf-8")?,
                    PyString::from_bytes(py, b"surrogatepass")?,
                ),
            )?
            .cast_into::<PyBytes>()?;
        drop(black_box(encoded));
        Ok(())
    };
    let time = timed(loops, || {
        if let Err(err) = once() {
            error = Some(err);
        }
    });
    error.map_or(Ok(time), Err)
}

/// Surrogates: copying the escaped bytes into a Python `bytes`.
#[pyfunction]
fn new_bytes(py: Python<'_>, data: &[u8], loops: usize) -> f64 {
    timed(loops, || {
        let bytes = PyBytes::new_with(py, black_box(data).len(), |buf| {
            buf.copy_from_slice(data);
            Ok(())
        });
        drop(black_box(bytes));
    })
}

/// Surrogates: decoding the escaped bytes with "surrogatepass".
#[pyfunction]
fn decode(data: Bound<'_, PyBytes>, loops: usize) -> PyResult<f64> {
    let mut error = None;
    let time = timed(loops, || {
        match PyString::from_encoded_object(&data, Some(c"utf-8"), Some(c"surrogatepass")) {
            Ok(result) => drop(black_box(result)),
            Err(err) => error = Some(err),
        }
    });
    error.map_or(Ok(time), Err)
}

/// What the unchanged `escape.rs` returns, to check it against the model.
#[pyfunction]
fn escaped<'py>(py: Python<'py>, data: &[u8], text: bool) -> PyResult<Bound<'py, PyBytes>> {
    let refused = |_| PyMemoryError::new_err(());
    if text {
        let result = escape::escape(utf8(data)?).map_err(refused)?;
        Ok(PyBytes::new(py, result.as_bytes()))
    } else {
        let result = escape::escape_bytes(data).map_err(refused)?;
        Ok(PyBytes::new(py, &result))
    }
}

#[pymodule]
fn steps(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(call, m)?)?;
    m.add_function(wrap_pyfunction!(call_refused, m)?)?;
    m.add_function(wrap_pyfunction!(to_str, m)?)?;
    m.add_function(wrap_pyfunction!(scan, m)?)?;
    m.add_function(wrap_pyfunction!(escape_all, m)?)?;
    m.add_function(wrap_pyfunction!(rust_alloc, m)?)?;
    m.add_function(wrap_pyfunction!(new_str, m)?)?;
    m.add_function(wrap_pyfunction!(new_unicode, m)?)?;
    m.add_function(wrap_pyfunction!(copy, m)?)?;
    m.add_function(wrap_pyfunction!(encode, m)?)?;
    m.add_function(wrap_pyfunction!(new_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(decode, m)?)?;
    m.add_function(wrap_pyfunction!(escaped, m)?)
}
