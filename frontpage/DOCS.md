# Front page

Allegra's page inside Home Assistant. Open it from the sidebar entry "Allegra". Every visitor is logged in to Home Assistant (ingress); the app opens no network port.

**Version 0.2: built for a phone first.** Readable text on a phone (0.1.x scaled text to the screen height and was unreadable on a phone), one column on a phone, two or three on a tablet or computer, dark mode follows the device.

**What it shows**
- A frame kept free for Allegra's artwork (shows idle.webp when the picture folder is on the hub).
- A box to ask Allegra, quick-ask buttons, and the last 4 answers (typed or spoken) with the LOCAL/CLAUDE badge.
- Weather now and 5 days (forecast read when the page opens, kept 10 min; no timer).
- Alarms and timers, shopping list, reminders, notes: read from the to-do lists when the page opens and whenever a list changes. Change them by voice or by typing to Allegra.
- News: the same lines Allegra reads aloud.
- Air purifier: on/off and presets, PM2.5, filter left.
- Lights: folded away, tap to open.

**Old notes (0.1.x)**
- Allegra, in the state the Voice PE is in (listening, thinking, speaking, interrupted, sleep).
- Tiles for the lights listed in the app's Configuration. They give the same result as speaking to her.
- One box. Typing filters the tiles at once. Enter sends the text to Allegra, through the same pipeline as the voice (same agent, same prefer-local rule).
- A badge on every finished request, typed or spoken: **LOCAL** (the hub handled it, no Claude, no cost) or **CLAUDE** (it went to Claude), with the time the intent step took.

**Animation is off by default** (parked; saves power). One still picture of Allegra and a word for her state. The button at the bottom right switches the animation on in that browser.

**Pictures:** Allegra's artwork is not in the public repository. Copy the folder `img` (the .webp files) to `share/frontpage/img` on the hub (the Samba share "share"). The page says so if they are missing.

**Safety:** the page never gets a Home Assistant token. The app talks to Home Assistant and offers the page state, a live event stream, send text, on/off/toggle for the listed lights, on/off/preset for the listed purifier, and read-only list items and forecast. Only a short list of harmless attributes is passed on.

**Rollback:** stop and uninstall the app. Nothing else changes on the hub.
