#!/usr/bin/with-contenv bashio
# Starts Journal with the Configuration tab's settings.
set -e
export JOURNAL_FOLDER="$(bashio::config 'folder')"
export SATELLITES="$(bashio::config 'satellites')"
export RECENT_LINES="$(bashio::config 'recent_lines')"
export RECENT_CHARS="$(bashio::config 'recent_chars')"
export ARCHIVE_MB="$(bashio::config 'archive_mb')"
export KEEP_LINES="$(bashio::config 'keep_lines')"
export POLL_SECONDS="$(bashio::config 'poll_seconds')"
export SKIP_TOOLS="$(bashio::config 'skip_tools')"
export PRIVATE_PHRASES="$(bashio::config 'private_phrases')"
export LOG_LEVEL="$(bashio::config 'log_level')"
exec /opt/journal/bin/python /opt/journal/journal.py
