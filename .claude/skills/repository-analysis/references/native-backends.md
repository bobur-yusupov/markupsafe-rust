# Native and compiled backends

Read this when a Python (or similar) package has, or is about to get, a compiled implementation behind a public API.

## Trace the binding

- Start at the public function and follow its import to the compiled module. Record the exported symbol, argument and return types, exceptions, and what happens on bad input (a C function returning NULL without an exception set is a contract nobody tests).
- Find the build target that produces the importable module (`setup.py` Extension, `Cargo.toml`/maturin, CMake, etc.) and any platform skips or build-failure fallbacks.
- Find the fallback: usually a `try/except ImportError` at import time. Note whether it warns. A silent fallback means a broken build still ships and still passes tests.

## Could the test pass without the native code?

Check whether tests import the backend directly, parametrize over backends, or overwrite the binding. If a missing extension makes tests skip rather than fail, the suite cannot detect a lost backend. Say so, and name the test that would have to fail.

## What is actually running

Prefer an executed probe in a fresh process against the installed environment: print the function, its `__module__`, and the module file path. A compiled artifact alone does not show what language built it, so look for build provenance (build logs, wheel metadata, a marker symbol) before attributing results to one implementation.

## For a migration

Name the boundary to preserve (module name, symbol, signature, init semantics such as multi-phase init or free-threading flags), the tests that define it, the files that are replacement candidates (source, build config, sdist manifest, CI), and the files that must not change (public Python API, pure-Python reference, type stubs). Flag untested behavior the replacement must decide on.
