#!/usr/bin/env python3
"""The campaign for the large cells (100 KB and more).

    python3 throughput.py --matrix main,sensitivity,malloc [--resume]

Worker, driver and options are those of latency.py. Throughput in MB/s is input
bytes / time, derived in the analysis from the recorded times per call.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import latency  # noqa: E402

if __name__ == "__main__":
    sys.exit(latency.main("throughput"))
