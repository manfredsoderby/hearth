#!/usr/bin/with-contenv bashio
# Starts Router with the Configuration tab's settings.
set -e
# The voice connector: a small Home Assistant integration that lets the Router sit in the voice pipeline's one agent slot.
if [ "$(bashio::config 'install_agent')" = "true" ] && [ -d /homeassistant ]; then
  dst=/homeassistant/custom_components/allegra_router
  if ! diff -rq /opt/agent/allegra_router "$dst" >/dev/null 2>&1; then
    mkdir -p /homeassistant/custom_components
    rm -rf "$dst"
    cp -r /opt/agent/allegra_router "$dst"
    bashio::log.warning "Installed or updated the voice connector (Allegra Router). Restart Home Assistant once to load it."
  fi
fi
export MODE="$(bashio::config 'mode')"
export ROUTER_FOLDER="$(bashio::config 'folder')"
export SATELLITES="$(bashio::config 'satellites')"
export SEARCH_URL="$(bashio::config 'search_url' | sed 's/^null$//')"
export INBOX_URL="$(bashio::config 'inbox_url')"
export CACHE_URL="$(bashio::config 'cache_url')"
export FEEDBACK_URL="$(bashio::config 'feedback_url')"
export NOTES_URL="$(bashio::config 'notes_url')"
export TIMERS_URL="$(bashio::config 'timers_url')"
export REMINDERS_URL="$(bashio::config 'reminders_url')"
export SCENES_URL="$(bashio::config 'scenes_url')"
export TRIVIA_URL="$(bashio::config 'trivia_url')"
export COLOURDLE_URL="$(bashio::config 'colourdle_url')"
export CONNECTIONS_URL="$(bashio::config 'connections_url')"
export PASPARET_URL="$(bashio::config 'pasparet_url')"
export BRIEFING_URL="$(bashio::config 'briefing_url')"
export VALIDATOR_URL="$(bashio::config 'validator_url')"
export LESSONS_URL="$(bashio::config 'lessons_url')"
export PRESENCE_URL="$(bashio::config 'presence_url')"
export READING_URL="$(bashio::config 'reading_url')"
export SHORT_ANSWERS="$(bashio::config 'short_answers')"
export SHORT_CHARS="$(bashio::config 'short_chars')"
export LEARN="$(bashio::config 'learn')"
export LANGUAGE="$(bashio::config 'language')"
export JOURNAL="$(bashio::config 'journal')"
export PRIVATE_PHRASES="$(bashio::config 'private_phrases')"
export LOG_TEXT="$(bashio::config 'log_text')"
export KEEP_LINES="$(bashio::config 'keep_lines')"
export POLL_SECONDS="$(bashio::config 'poll_seconds')"
export LOG_LEVEL="$(bashio::config 'log_level')"
export INSTALL_AGENT="$(bashio::config 'install_agent')"
exec /opt/router/bin/python /opt/router/router.py
