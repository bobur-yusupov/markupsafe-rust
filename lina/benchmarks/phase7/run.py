#!/usr/bin/env python3
"""Phase 7: the Phase 6 harness with the new Rust build as a further backend.

    python3 run.py setup                 # build and verify the new environment
    python3 run.py all [--resume]        # every measurement, one by one
    python3 run.py latency|throughput|memory [options of that script]

Backends: python, c and rust are the environments of Phase 6, byte for byte. The
Rust one still converts through UTF-8. rust_direct reads and writes CPython's
string storage. c_aa and rust_direct_aa repeat a build under a second name, which
shows how far two identical programs differ.

The harness files of Phase 6 are imported and not changed. This file replaces
their list of backends, the provenance file and the way workers are started, so
that workers see the same settings.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
REPO = BENCH.parents[1]
WORK = BENCH / ".work"
RESULTS = HERE / "results"
PROVENANCE = RESULTS / "provenance.json"
sys.path.insert(0, str(BENCH))

NEW = "rust_direct"
REFERENCE_S = 0.000487  # calibration of the Phase 6 campaigns on mains power
PYTHON = "/usr/bin/python3.14"
SOURCES = ("rust", "src", "pyproject.toml", "setup.py", "README.md", "LICENSE.txt")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- Setup --------------------------------------------------------------------


def setup() -> None:
    """Build the working tree like setup_envs.sh builds HEAD, and verify it."""
    import verify_envs

    source = WORK / "src" / NEW
    for path in (source, WORK / "wheels" / NEW, WORK / "env" / NEW):
        shutil.rmtree(path, ignore_errors=True)
    tracked = subprocess.check_output(
        ["git", "-C", REPO, "ls-files", "--", *SOURCES], text=True
    ).split("\n")
    for name in filter(None, tracked):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, source / name)

    env = os.environ | {"CARGO_TARGET_DIR": str(WORK / f"target-{NEW}")}
    log = subprocess.run(
        [REPO / ".venv/bin/maturin", "build", "--release", "--locked", "-v"]
        + ["-i", PYTHON, "--out", WORK / "wheels" / NEW],
        cwd=source, env=env, check=True, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    ).stdout  # fmt: skip
    (WORK / "logs" / f"{NEW}.log").write_text(log)
    python = WORK / "env" / NEW / "bin/python"
    wheel = next((WORK / "wheels" / NEW).glob("*.whl"))
    subprocess.check_call(["uv", "venv", "-q", "--python", PYTHON, python.parents[1]])
    subprocess.check_call(
        ["uv", "pip", "install", "-q", "--python", python, "pyperf==2.11.0", wheel]
    )

    provenance = json.loads((BENCH / "results/provenance.json").read_text())
    provenance["phase6_head"] = provenance.pop("repository_head")
    environments = provenance["environments"]
    environments.pop("c_o3")  # the machine code of c, see the Phase 6 report
    for name in (*environments, NEW):
        info = json.loads(
            verify_envs.run(
                str(WORK / f"env/{name}/bin/python"), "-I", "-c", verify_envs.PROBE
            )
        )
        if name == NEW:
            assert info["pyo3_marker"], "not a Rust extension"
            package = Path(info["package"]).parent
            old = Path(environments["rust"]["package"]).parent
            for file in ("__init__.py", "_native.py", "_speedups.c"):
                assert sha(package / file) == sha(old / file), file
            info["source_sha256"] = {
                name: sha(source / "rust" / name)
                for name in (
                    *("src/lib.rs", "src/binding.rs", "src/escape.rs"),
                    *("build.rs", "Cargo.toml", "Cargo.lock"),
                )
            }
            info["wheel"] = wheel.name
        else:
            known = environments[name]["sha256"]
            assert info["sha256"] == known, f"{name} is not the Phase 6 build"
        environments[name] = environments.get(name, {}) | info
    hashes = {e["sha256"] for e in environments.values()}
    assert len(hashes) == len(environments), "two environments share one binary"
    RESULTS.mkdir(exist_ok=True)
    PROVENANCE.write_text(json.dumps(provenance, indent=2) + "\n")
    print(f"{NEW}: {environments[NEW]['sha256'][:16]}, verified {len(hashes)}")


# --- The harness of Phase 6 with other settings ---------------------------------


def timing(script: str) -> int:
    import latency

    every = ("python", "c", "rust", NEW)
    latency.PROVENANCE = PROVENANCE
    latency.ENV_OF = {name: name for name in every}
    latency.ENV_OF |= {"c_aa": "c", f"{NEW}_aa": NEW}
    latency.MATRIX_BACKENDS = dict.fromkeys(latency.MATRIX_BACKENDS, every)
    latency.MATRIX_BACKENDS["sensitivity"] = ("c", "c_aa", NEW, f"{NEW}_aa")

    def worker_command(backend: str, *args: str) -> list[str]:
        python = WORK / "env" / latency.ENV_OF[backend] / "bin/python"
        return [str(python), "-I", "-B", __file__, "worker", *args]

    latency.worker_command = worker_command
    measure = latency.measure_reference

    def measure_reference():
        """Wait for a quiet machine. Added after the first throughput campaign took
        its reference on a busy one and stopped itself in round 2."""
        for _ in range(60):
            value, version = measure()
            if abs(value / REFERENCE_S - 1) <= 0.03:
                return value, version
            print(f"machine busy, calibration {value * 1000:.3f} ms", flush=True)
            time.sleep(20)
        raise latency.Stop("the machine did not become quiet within 20 minutes")

    latency.measure_reference = measure_reference
    if script == "worker":
        return latency.entry()
    return latency.main(script)


def memory() -> None:
    import memory as harness

    harness.BACKENDS = ("python", "c", "rust", NEW)

    def load_backend(backend: str):
        import markupsafe

        info = json.loads(PROVENANCE.read_text())["environments"][backend]
        assert markupsafe.__file__ == info["package"], markupsafe.__file__
        function = markupsafe._escape_inner
        if backend == "python":
            assert function.__module__ == "markupsafe._native"
            return function, None
        from markupsafe import _speedups

        assert function is _speedups._escape_inner
        assert sha(Path(_speedups.__file__)) == info["sha256"], backend
        return function, info["sha256"]

    harness.load_backend = load_backend
    harness.__file__ = __file__  # what run_worker() starts
    harness.main()


# --- Order of the campaign ------------------------------------------------------

STEPS = (
    ("latency", "main,sensitivity,malloc", "latency"),
    ("throughput", "main,sensitivity,malloc", "throughput"),
    ("latency", "expansion", "latency-expansion"),
    ("throughput", "expansion", "throughput-expansion"),
    ("throughput", "content", "throughput-content"),
)


def campaign(resume: bool) -> int:
    for script, matrix, name in STEPS:
        out = RESULTS / f"{name}.json"
        command = [sys.executable, "-B", __file__, script, "--matrix", matrix]
        command += ["--out", str(out)]
        if resume and out.with_suffix(".jsonl").exists():
            if json.loads(out.read_text())["campaign"]["finished"]:
                continue
            command.append("--resume")
        print(f"== {name}", flush=True)
        if status := subprocess.call(command):
            return status
    out = RESULTS / "memory.json"
    print("== memory", flush=True)
    return subprocess.call([sys.executable, "-B", __file__, "memory", "--out", out])


def main() -> int | None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "--worker":  # started by memory.run_worker()
        return memory()
    del sys.argv[1:2]
    if command == "setup":
        return setup()
    if command == "all":
        return campaign("--resume" in sys.argv)
    if command in ("latency", "throughput", "worker"):
        return timing(command)
    if command == "memory":
        return memory()
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
