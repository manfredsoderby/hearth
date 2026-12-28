#!/usr/bin/with-contenv bashio
# Starts Take back with the Configuration tab's settings.
set -e
export FOLDER="$(bashio::config 'folder')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/takeback/bin/python /opt/takeback/app.py
