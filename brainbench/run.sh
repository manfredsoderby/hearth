#!/usr/bin/with-contenv bashio
set -e
for k in threads repeats accuracy busy_test model_cores vera_uri stt_uri; do
  export "BB_${k^^}=$(bashio::config "$k")"
done
exec /opt/bb/bin/python /opt/bb/bench.py
