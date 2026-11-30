#!/usr/bin/with-contenv bashio
# Starts Voice ID with the Configuration tab's settings.
set -e
export MODE="$(bashio::config 'mode')"
export RECORD_SPEAKER="$(bashio::config 'record_speaker')"
export RECORD_SAMPLES="$(bashio::config 'record_samples')"
export THRESHOLD="$(bashio::config 'threshold')"
export UPSTREAM="$(bashio::config 'upstream')"
export VOICEID_FOLDER="$(bashio::config 'folder')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/voiceid/bin/python /opt/voiceid/voiceid.py
