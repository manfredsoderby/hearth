#!/usr/bin/with-contenv bashio
# Starts List link with the Configuration tab's settings.
set -e
if bashio::config.has_value 'fire_url'; then export FIRE_URL="$(bashio::config 'fire_url')"; fi
if bashio::config.has_value 'token'; then export TOKEN="$(bashio::config 'token')"; fi
export LIST_ENTITY="$(bashio::config 'list_entity')"
export WAIT_S="$(bashio::config 'wait_seconds')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/shoplink/bin/python /opt/shoplink/app.py
