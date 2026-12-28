#!/usr/bin/with-contenv bashio
# Starts Calendar with the Configuration tab's settings.
set -e
export PEOPLE="$(bashio::config 'people')"
export SHARED="$(bashio::config 'shared')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/sharedcal/bin/python /opt/sharedcal/app.py
