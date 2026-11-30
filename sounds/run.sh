#!/usr/bin/with-contenv bashio
# Copies the bundled sounds to /media/allegra. Files with other names in that folder are left alone.
set -e
mkdir -p /media/allegra
for f in /sounds/*; do
  cp -f "$f" /media/allegra/
  bashio::log.info "Copied $(basename "$f") to media/allegra"
done
