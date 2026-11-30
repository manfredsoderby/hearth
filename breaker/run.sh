#!/usr/bin/with-contenv bashio
# Starts Breaker with the Configuration tab's budgets.
set -e
export STARTED_JAR="$(bashio::config 'started_jar_usd')"
export STARTED_REFILL="$(bashio::config 'started_refill_usd_per_hour')"
export UNSTARTED_JAR="$(bashio::config 'unstarted_jar_usd')"
export UNSTARTED_REFILL="$(bashio::config 'unstarted_refill_usd_per_hour')"
export PROMPT_TOKENS="$(bashio::config 'prompt_tokens')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/breaker/bin/python /opt/breaker/breaker.py
