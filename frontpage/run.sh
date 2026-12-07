#!/usr/bin/with-contenv bashio
# Starts Front page with the Configuration tab's settings.
set -e
export SATELLITE="$(bashio::config 'satellite')"
export LIGHTS="$(bashio::config 'lights' | tr -d '[]"' | tr -d ' \n' )"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/frontpage/bin/python /opt/frontpage/frontpage.py
