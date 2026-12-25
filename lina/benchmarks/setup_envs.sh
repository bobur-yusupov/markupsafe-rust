#!/usr/bin/env bash
# Build the benchmark environments from clean sources.
#
#   python  upstream, extension build disabled: the genuine pure Python fallback
#   c       upstream, compiled with the flags of the system Python (the baseline)
#   c_o3    the same source with -O3, to check fairness against Cargo's -O3
#   rust    this repository at HEAD
#
# Everything goes to lina/benchmarks/.work, which is ignored by Git.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
work="$here/.work"
python=${PYTHON:-/usr/bin/python3.14}
maturin=${MATURIN:-$repo/.venv/bin/maturin}
upstream=4e111271b1494995708a9e878a10829b5e10c7ba

if [ -n "$(git -C "$repo" status --porcelain -- rust src pyproject.toml)" ]; then
    echo "rust/, src/ or pyproject.toml has uncommitted changes" >&2
    exit 1
fi

rm -rf "$work"
mkdir -p "$work"/{src,wheels,logs}
echo '*' > "$work/.gitignore"

for name in python c c_o3; do
    mkdir "$work/src/$name"
    git -C "$repo" archive "$upstream" | tar x -C "$work/src/$name"
done
mkdir "$work/src/rust"
git -C "$repo" archive HEAD | tar x -C "$work/src/rust"

build() { # name, environment assignments...
    local name=$1
    shift
    env "$@" uv build --wheel --verbose --python "$python" \
        -o "$work/wheels/$name" "$work/src/$name" > "$work/logs/$name.log" 2>&1
}

# CFLAGS replaces the flags of the system Python, so repeat them and change -O2.
o3=$("$python" -c 'import sysconfig
print(sysconfig.get_config_var("CFLAGS").replace("-O2", "-O3"))')

pids=()
build python CC=/bin/false & pids+=($!)
build c CIBUILDWHEEL=1 & pids+=($!)
build c_o3 CIBUILDWHEEL=1 CFLAGS="$o3" & pids+=($!)
(cd "$work/src/rust" && CARGO_TARGET_DIR="$work/target" \
    "$maturin" build --release --locked -i "$python" \
    --out "$work/wheels/rust" -v > "$work/logs/rust.log" 2>&1) & pids+=($!)
for pid in "${pids[@]}"; do wait "$pid"; done

for name in python c c_o3 rust; do
    uv venv -q --python "$python" "$work/env/$name"
    uv pip install -q --python "$work/env/$name/bin/python" \
        "pyperf==2.11.0" "$work/wheels/$name"/*.whl
done

"$python" "$here/verify_envs.py"
