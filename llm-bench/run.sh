#!/bin/sh
# Starts Ollama, runs the benchmark once, keeps the server up so results can be read, models stay in /data.
export OLLAMA_MODELS=/data/models OLLAMA_HOST=127.0.0.1:11434 OLLAMA_KEEP_ALIVE=30m
/bin/ollama serve >/tmp/ollama.log 2>&1 &
exec python3 -u /bench.py
