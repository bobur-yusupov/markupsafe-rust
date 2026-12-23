# Rust backend compatibility tests

Compares the installed Rust `markupsafe._speedups` with the reference
`src/markupsafe/_speedups.c`, which is compiled into a temporary directory
during the test session. Covers backend provenance, fixed categories, 20,000
seeded random cases, argument errors, the public API and module initialisation.

`markupsafe` silently falls back to pure Python when the extension cannot be
imported, so the provenance tests must pass for any other result to count.

## Running

Build and install the Rust extension first. A C compiler (`CC`, default `cc`)
and the Python headers are required. Missing ones fail the run.

    python -m pytest lina/tests -v

Add `-s -k random` to print the random case counts. `LINA_C_SOURCE` overrides
the location of the C source.

## Known differences from the C backend

- `_escape_inner` with a non-`str` argument raises `TypeError`. C raises
  `SystemError`.
- The Rust extension does not load in subinterpreters. It raises `ImportError`,
  so `markupsafe` uses the pure Python `_native` backend there.
