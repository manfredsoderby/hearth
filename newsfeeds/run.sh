#!/usr/bin/with-contenv bash
# with-contenv hands the app the SUPERVISOR_TOKEN (needed to set sensor.allegra_news).
exec /usr/bin/python3 -u /opt/newsfeeds.py
