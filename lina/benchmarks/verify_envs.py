"""Prove that each environment runs the implementation it is named after.

Writes results/provenance.json and exits with an error on any mismatch.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
WORK = HERE / ".work"
UPSTREAM = "4e111271b1494995708a9e878a10829b5e10c7ba"

PROBE = r"""
import hashlib, json, sys
import markupsafe
from markupsafe import _native

f = markupsafe._escape_inner
try:
    from markupsafe import _speedups
except ImportError:
    path = None
else:
    path = _speedups.__file__
    assert f is _speedups._escape_inner
    assert path in open("/proc/self/maps").read()
if path is None:
    assert f is _native._escape_inner

samples = ["", "plain", "&<>'\"", "a&amp;b", "\xe4<\xf6", "\u4e2d&\u6587",
           "\U0001f980<", "\ud800<\udfff", "\0<"]
table = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;",
                       "'": "&#39;", '"': "&#34;"})
for s in samples:
    want = s.translate(table)
    assert f(s) == want
    assert str(markupsafe.escape(s)) == want
data = open(path, "rb").read() if path else b""
print(json.dumps({
    "package": markupsafe.__file__,
    "extension": path,
    "sha256": hashlib.sha256(data).hexdigest() if path else None,
    "pyo3_marker": b"pyo3_runtime" in data,
    "function_module": f.__module__,
    "python": sys.version,
}))
"""


def run(*cmd: str, cwd: Path = WORK) -> str:
    return subprocess.run(
        cmd, cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    out: dict[str, object] = {
        "repository_head": run("git", "rev-parse", "HEAD", cwd=REPO),
        "upstream_commit": UPSTREAM,
        "tools": {
            "gcc": run("gcc", "--version").splitlines()[0],
            "rustc": run("rustc", "--version"),
            "cargo": run("cargo", "--version"),
            "maturin": run(str(REPO / ".venv/bin/maturin"), "--version"),
            "python": platform.python_version(),
            "kernel": platform.release(),
        },
    }
    envs = {}

    for name in ("python", "c", "c_o3", "rust"):
        info = json.loads(run(str(WORK / f"env/{name}/bin/python"), "-I", "-c", PROBE))
        wheel = next((WORK / "wheels" / name).glob("*.whl"))

        with zipfile.ZipFile(wheel) as z:
            built = [n for n in z.namelist() if n.endswith(".so")]
            files = {
                n: sha(z.read(n)) for n in z.namelist() if n.endswith((".py", ".c"))
            }
            assert len(built) == (name != "python"), (name, built)

            if built:
                assert sha(z.read(built[0])) == info["sha256"], name

        assert (info["extension"] is None) == (name == "python"), name
        assert info["pyo3_marker"] == (name == "rust"), name
        log = (WORK / "logs" / f"{name}.log").read_text()

        if name.startswith("c"):
            info["compile_command"] = re.findall(r"^.*gcc .*-c .*$", log, re.M)
        elif name == "rust":
            info["compile_command"] = [
                m[:900]
                for m in re.findall(r"rustc --crate-name _speedups .*", log)
            ]

        envs[name] = {**info, "wheel": wheel.name, "python_files": files}

    frontend = {tuple(sorted(e["python_files"].items())) for e in envs.values()}
    assert len(frontend) == 1, "the environments have different Python or C sources"
    hashes = {e["sha256"] for n, e in envs.items() if n != "python"}
    assert len(hashes) == 3, "two environments share one binary"
    out["environments"] = envs
    path = HERE / "results" / "provenance.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"verified {len(envs)} environments, wrote {path.relative_to(REPO)}")


if __name__ == "__main__":
    sys.exit(main())
