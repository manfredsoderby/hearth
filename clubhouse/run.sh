#!/usr/bin/with-contenv bashio
# Starts Clubhouse with the Configuration tab's settings.
set -e
export LIST_ENTITY="$(bashio::config 'list_entity')"
export OUTSIDE="$(bashio::config 'outside')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/clubhouse/bin/python /opt/clubhouse/app.py
