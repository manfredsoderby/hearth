#!/usr/bin/with-contenv bashio
# Starts the purifier bridge with the Configuration tab's settings and the hub's MQTT broker credentials.
set -e
export PURIFIER_HOST="$(bashio::config 'host')"
export PURIFIER_ROOM="$(bashio::config 'room')"
export LOG_LEVEL="$(bashio::config 'log_level')"
export MQTT_HOST="$(bashio::services mqtt 'host')"
export MQTT_PORT="$(bashio::services mqtt 'port')"
export MQTT_USER="$(bashio::services mqtt 'username')"
export MQTT_PASSWORD="$(bashio::services mqtt 'password')"
# Plain UDP over whatever address family the target needs: the default udp6 transport fails in containers without IPv6
export AIOCOAP_CLIENT_TRANSPORT=simple6
exec /opt/purifier/bin/python /opt/purifier/purifier.py
