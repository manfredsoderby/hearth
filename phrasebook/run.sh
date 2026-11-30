#!/usr/bin/with-contenv bashio
# Starts Phrasebook with the Configuration tab's settings.
set -e
export PHRASEBOOK_FOLDER="$(bashio::config 'folder')"
export KEEP_DAYS="$(bashio::config 'keep_days')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/phrasebook/bin/python /opt/phrasebook/phrasebook.py
