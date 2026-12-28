#!/bin/sh
# The same test on a Mac, CPU only, to compare models and how well they understand. Its speeds are not the hub's.
# Needs llama.cpp first:  brew install llama.cpp
# Then:  sh run_mac.sh   and open http://127.0.0.1:8099
cd "$(dirname "$0")" || exit 1
export BB_DATA="$HOME/brainbench-data" BB_THREADS=4 BB_BUSY_TEST=false BB_SERVER_ARGS="--device none"
mkdir -p "$BB_DATA"
exec python3 bench.py
