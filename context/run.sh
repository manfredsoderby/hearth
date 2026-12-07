#!/usr/bin/with-contenv bashio
# Starts Context with the Configuration tab's settings.
set -e
export SATELLITE="$(bashio::config 'satellite')"
export MARGIN="$(bashio::config 'margin_seconds')"
export WINDOW="$(bashio::config 'interrupt_window_seconds')"
export CLEAR_AFTER="$(bashio::config 'clear_after_seconds')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/context/bin/python /opt/context/context.py
