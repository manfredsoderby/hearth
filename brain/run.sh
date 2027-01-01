#!/usr/bin/with-contenv bashio
set -e
if [ "$(bashio::config 'install_agent')" = "true" ] && [ -d /homeassistant ]; then
  dst=/homeassistant/custom_components/allegra_local
  if ! diff -rq /opt/agent/allegra_local "$dst" >/dev/null 2>&1; then
    mkdir -p /homeassistant/custom_components
    rm -rf "$dst"
    cp -r /opt/agent/allegra_local "$dst"
    bashio::log.warning "Installed or updated the Allegra Local agent. Restart Home Assistant once to load it."
  fi
fi
export THREADS="$(bashio::config 'threads')"
exec python3 /opt/brain/serve.py
