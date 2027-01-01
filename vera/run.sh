#!/usr/bin/with-contenv bashio
# Starts Vera with the options set on the app's Configuration tab, and tells Home Assistant where she is.
set -e

export VERA_INT8="$(bashio::config 'int8')"
export VERA_TEMP="$(bashio::config 'temperature')"
export VERA_TEMP_CALM="$(bashio::config 'calm_temperature')"
export VERA_DATA=/data
export VERA_SAY_UNHEARD="$(bashio::config 'say_unheard')"
export VERA_LEVEL="$(bashio::config 'level')"
if [ "$(bashio::config 'voice')" = "original" ]; then
  export VERA_VOICE=vera                                # Kyutai's original preset
else
  export VERA_VOICE=/opt/vera/voices/vera.safetensors   # made from cleaned p229 recordings (29 Nov 2026)
fi

# Offer Vera to Home Assistant's Wyoming integration (it appears under Discovered); harmless if it fails
(
  sleep 30
  bashio::discovery "wyoming" "$(bashio::var.json uri "tcp://$(hostname):10210")" >/dev/null \
    || bashio::log.warning "Discovery failed: add the Wyoming integration by hand (host $(hostname), port 10210)"
) &

# Optional: keep Vera on chosen processor cores (e.g. "4,5"), so a local model can have the others. Empty: any core.
CORES="$(bashio::config 'cpu_cores')"
PIN=()
if [ -n "${CORES}" ] && [ "${CORES}" != "null" ]; then
  PIN=(taskset -c "${CORES}")
fi

exec "${PIN[@]}" /opt/vera/bin/python /opt/vera/vera_wyoming.py --uri tcp://0.0.0.0:10210
