# Finding entry points in an unfamiliar stack

Look at the manifest first; it names the package roots and public surface.

| Ecosystem | Manifest and entry hints |
|---|---|
| Python | `pyproject.toml` (`[project.scripts]`, `[tool.setuptools]`), `setup.py`, `src/<pkg>/__init__.py` exports, `__main__.py` |
| Rust | `Cargo.toml` (`[[bin]]`, `[lib]`, workspace members), `src/main.rs`, `src/lib.rs` |
| JS/TS | `package.json` (`main`, `exports`, `bin`, workspaces), `tsconfig.json` |
| Go | `go.mod`, `cmd/*/main.go`, exported identifiers in the package |
| JVM | `pom.xml`/`build.gradle`, `Main` classes, service declarations |
| C/C++ | `CMakeLists.txt`/`Makefile` targets, `main`, public headers |

Then: CI workflows show the real build and test commands; tests and docs show intended usage; `git log -- <path>` shows what is recent.

Large repos: do not read everything. Pick the package that owns the question, read its manifest and its entry point, follow one operation, and sample neighbors only where the trace crosses into them. Say which parts you did not read.

Generated, vendored or built code (`vendor/`, `dist/`, `*.min.js`, protobuf output, `.so` files) is evidence of how something is built, not of how it is designed; trace to the source that generates it.
