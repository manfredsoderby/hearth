#!/usr/bin/with-contenv bashio
# Starts Inbox with the Configuration tab's settings.
set -e
export INBOX_FOLDER="$(bashio::config 'folder')"
export JOURNAL="$(bashio::config 'journal')"
export WAIT_SECONDS="$(bashio::config 'wait_seconds')"
export SCAN_SECONDS="$(bashio::config 'scan_seconds')"
export CAPTURE="$(bashio::config 'capture_failures')"
export REPORT_COST="$(bashio::config 'report_cost')"
export NAMES="$(bashio::config 'names' | sed 's/^null$//')"
export BLOCKED_WORDS="$(bashio::config 'blocked_words' | sed 's/^null$//')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/inbox/bin/python /opt/inbox/inbox.py
