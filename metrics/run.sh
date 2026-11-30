#!/usr/bin/with-contenv bashio
# Starts Metrics with the Configuration tab's settings.
set -e
export REPORT_FOLDER="$(bashio::config 'folder')"
export REPORT_INTERVAL="$(bashio::config 'interval_seconds')"
export REPORT_KEEP_DAYS="$(bashio::config 'keep_days')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/metrics/bin/python /opt/metrics/metrics.py
