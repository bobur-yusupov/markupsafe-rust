#!/bin/sh
# All measurements of Phase 6, strictly one after another, about 55 minutes.
# Needs mains power and an otherwise idle machine. Stops at the first failure.
#
# Usage: ./setup_envs.sh && ./run_all.sh
# Pilot first: python3 latency.py --matrix pilot; python3 throughput.py --matrix pilot
set -ex
cd "$(dirname "$0")"
if [ -e results/latency.json ]; then
    echo "results/ already holds a campaign; move it away first" >&2
    exit 1
fi
python3 -B latency.py --matrix main,sensitivity,malloc
python3 -B throughput.py --matrix main,sensitivity,malloc
python3 -B latency.py --matrix expansion
python3 -B throughput.py --matrix expansion
python3 -B throughput.py --matrix content
python3 -B memory.py
python3 -B profiling/run.py
