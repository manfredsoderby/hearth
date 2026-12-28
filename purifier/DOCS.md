# Philips purifier

Connects a Philips air purifier to Home Assistant over your local network, using the purifier's own
encrypted protocol (CoAP). No Philips cloud account or internet connection is involved.

Tested with: AC0950/10, firmware 0.3.3.

## Setup
1. Install and start the **Mosquitto broker** app, and add the MQTT integration.
2. Give the purifier a fixed IP address in your router, then enter it under **host** on the Configuration tab.
3. Start the app. The purifier appears as a device with:
   - a fan (on/off, presets auto, sleep, turbo)
   - PM2.5, allergen index, filter and pre-filter remaining
   - child lock and beep switches, signal strength and error code

## Short drops
The purifier sometimes leaves requests unanswered, now and then for a minute or two. The app keeps retrying and
logs it, and Home Assistant shows the purifier as unavailable only after three minutes without an answer.

## MQTT topics
- `home/<room>/purifier/state` — the full status as JSON (retained)
- `home/<room>/purifier/availability` — `online` / `offline`
- `home/<room>/purifier/set/<power|preset|child_lock|beep>` — commands

## Credits
The encrypted CoAP protocol is handled by [philips-airctrl](https://github.com/tinkerologie/philips-airctrl)
(Apache 2.0), building on work by betaboon.
