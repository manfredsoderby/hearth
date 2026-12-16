#!/usr/bin/with-contenv bashio
set -e
export RUN_LLM="$(bashio::config 'run_llm')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/ib/bin/python /opt/ib/bench.py
