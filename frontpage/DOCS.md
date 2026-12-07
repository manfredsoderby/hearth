# Front page

Allegra's page inside Home Assistant. Open it from the sidebar entry "Allegra". Every visitor is logged in to Home Assistant (ingress); the app opens no network port.

**What it shows**
- Allegra, in the state the Voice PE is in (listening, thinking, speaking, interrupted, sleep).
- Tiles for the lights listed in the app's Configuration. They give the same result as speaking to her.
- One box. Typing filters the tiles at once. Enter sends the text to Allegra, through the same pipeline as the voice (same agent, same prefer-local rule).
- A badge on every finished request, typed or spoken: **LOCAL** (the hub handled it, no Claude, no cost) or **CLAUDE** (it went to Claude), with the time the intent step took.

**Animation is off by default** (parked; saves power). One still picture of Allegra and a word for her state. The button at the bottom right switches the animation on in that browser.

**Pictures:** Allegra's artwork is not in the public repository. Copy the folder `img` (the .webp files) to `share/frontpage/img` on the hub (the Samba share "share"). The page says so if they are missing.

**Safety:** the page never gets a Home Assistant token. The app talks to Home Assistant and offers the page four things only: state, a live event stream, send text, and on/off/toggle for the listed lights.

**Rollback:** stop and uninstall the app. Nothing else changes on the hub.
