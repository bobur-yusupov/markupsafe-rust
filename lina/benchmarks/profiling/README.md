# Profiling: where the time goes

    python3 lina/benchmarks/profiling/run.py          # all parts, 4 to 6 minutes
    python3 lina/benchmarks/profiling/run.py --quick --out /tmp/x.json    # 15 s smoke test

Run it on a quiet machine, on mains power, with nothing else measuring. It needs the environments
from `../setup_envs.sh`, `cargo` with PyO3 in its cache, `gcc` and binutils. `--quick --all-cells`
visits every cell once (1 minute). Smoke tests do not apply the rejection rules, and their numbers
are not results.

Workers run one at a time on CPU 2, `run.py` itself on the E-cores. The rules for calibration,
throttling and power state are those of METHODOLOGY.md, section 7. Rejected blocks are repeated,
which makes the run longer.

| Output | Content |
|---|---|
| `../results/profiling.json` | all records, their machine state and hashes, and the summary |
| `summary.txt` | the summary as tables |
| `disassembly.txt` | the hot loops of the installed binaries, with notes |
| `../.work/profiling-records.jsonl` | raw records, written at once, in case a run is interrupted |

## Parts

**steps** times each step alone (`steps/`, a Rust crate that includes the unchanged
`rust/src/escape.rs`), and the installed `_escape_inner` in the same process.

- The count pass is private in `escape.rs`. It is timed by refusing the allocation that follows it.
  For the C module, CPython's allocator refuses `PyUnicode_New`, and the cost of the error, measured
  with a two-character string, is subtracted. Below 1 KB that error costs more than the counting, so
  there is no split for C at 100 B.
- `write_pass_derived` is a difference, not a measurement. A negative value means "not resolved".
- For Rust, `sum_to_call_ratio` compares the sum of the steps with the whole call. It need not be 1:
  a pass that is repeated alone may be predicted better or worse than inside the call. For C the sum
  is 1 by construction and proves nothing.
- `call`, `get_utf8` and `conversion_share` are for a string whose UTF-8 is already cached. The
  first call on a non-ASCII string also pays `encode_cold`.
- `create_str` includes validation, allocation and copying. `for_scale_memcpy_of_output` is a plain
  copy of the same bytes. It is not a part of the sum.
- Runs with the fixed malloc policy, so that no step causes page faults that belong to another.

**order** compares the same characters as a repeated block of 200 and shuffled. The counts are
equal, so a difference comes from the order. Branch prediction is the plausible reason, but this is
**indirect evidence**: branch misses are not counted. `ascii_letters` is the control: no branch
there depends on the order, so its ratio should be 1.

**faults** gives minor page faults per call, with the default and the fixed malloc policy.
`extra_share_of_default` contains everything the policy changes: faults, `mmap`, `munmap`, `brk` and
cache effects. It is an upper limit for the faults.

**control** and **sample**: a sampling profiler (`sampler.c`, loaded with ctypes rather than
`LD_PRELOAD`, so that start-up is not sampled). A timer interrupts about every 0.2 ms, at irregular
intervals. First it must find the known split of two C functions within 3 percentage points,
otherwise the part is dropped.

- Reliable: the share per module, and per function where the file has symbols.
- In Rust everything is inlined into one function. The count and write passes are told apart by
  address, for exactly the binary with the recorded hash (`disasm.py`). The same is done for C.
- `python3.14` and libc are stripped. Internal functions appear as addresses. Their bounds come from
  the unwind table, and no name is guessed.
- Kernel time (page faults) is counted at the instruction that caused it.
- Uses the default malloc policy, unlike **steps**.

## Unavailable

Cycles, instructions, cache misses and branch misses: `perf_event_paranoid` is 4 and stays so. They
are not estimated. There is no split inside CPython's functions, such as validating against copying.
