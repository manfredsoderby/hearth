#!/usr/bin/with-contenv bashio
# Starts Front page with the Configuration tab's settings.
set -e
export SATELLITE="$(bashio::config 'satellite')"
export LIGHTS="$(bashio::config 'lights|join(",")')"
export PURIFIER="$(bashio::config 'purifier')"
export WEATHER="$(bashio::config 'weather')"
export SENSORS="$(bashio::config 'sensors|join(",")')"
export LISTS="$(bashio::config 'lists|join(",")')"
export MUSIC="$(bashio::config 'music|join(",")')"
export TIMERS_URL="$(bashio::config 'timers_url')"
export PARTY_PORT="$(bashio::config 'party_port')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/frontpage/bin/python /opt/frontpage/frontpage.py
