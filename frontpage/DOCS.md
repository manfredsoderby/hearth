# Front page

Allegra's page inside Home Assistant. Open it from the sidebar entry "Allegra". Every visitor is logged in to Home Assistant (ingress); the app opens no network port.

**Version 0.3: one search bar and a blank canvas.** Nothing else at rest.
- The search bar finds everything: lamps, the air purifier, the lists (alarms, reminders, shopping, notes), weather and news. Typing filters at once. The top line sends what you typed to Allegra.
- Tap **+** on any result to put it on your canvas as a button. "Make … a button" turns a typed question into a button that asks Allegra.
- "Edit buttons" removes buttons. Buttons are kept on the hub per Home Assistant user, so each person has their own canvas on every device.
- Lamps toggle on tap; the other buttons open a panel (list items, forecast, news, purifier controls).
- An answer appears under the bar and fades after 30 s unless pinned. Spoken answers show there too.

**0.8: the painted Lights menu.** One row per room; the room's painting switches it on and off, and the row opens into a pad: up and down is brightness, left to right is warm to cool, with a slider beside and below it. A room with several lamps has a drop-down to move one of them, and "Match warmth" (hold for brightness too). The lamps' own scenes and "All lights off" are still there. Opening a row switches nothing on. The paintings are in `www/art`; the font is Cormorant Garamond (`www/fonts/OFL-Cormorant.txt`).

**0.9: the painted front page.** Allegra in a painting (day and night follow the phone's light or dark setting), the search bar in the middle, the date and time, and one button in the corner that opens the painted menus. "Edit buttons" is inside that drawer. The font is JetBrains Mono (`fonts/OFL-JetBrainsMono.txt`).

**Paintings for special days:** put the picture and a `captions.json` in `share/frontpage/doodles` on the hub (the Samba share), or in `www/doodles` in this app. `captions.json` is a list such as `[{"date":"2027-01-09","caption":"The iPhone turns 20"}]`; add `"to"` for several days and `"file"` if the picture is not named after the date. A day changes only when its picture is there.

**0.8.1.** The Air mode in use is filled in; volume changes the player that play and pause act on, and names it; a red **Stop alarm** button shows while an alarm rings.

**0.6: Settings.** A Settings tile is always on the page and leads to Home Assistant and its settings. To open Allegra first, set Home Assistant's default dashboard to Allegra (system-wide setting `default_panel`; the ☰ menu still reaches everything else). To undo, pick Overview again under Settings > Dashboards.

**Old notes (0.1.x)**
- Allegra, in the state the Voice PE is in (listening, thinking, speaking, interrupted, sleep).
- Tiles for the lights listed in the app's Configuration. They give the same result as speaking to her.
- One box. Typing filters the tiles at once. Enter sends the text to Allegra, through the same pipeline as the voice (same agent, same prefer-local rule).
- A badge on every finished request, typed or spoken: **LOCAL** (the hub handled it, no Claude, no cost) or **CLAUDE** (it went to Claude), with the time the intent step took.

**Animation is off by default** (parked; saves power). One still picture of Allegra and a word for her state. The button at the bottom right switches the animation on in that browser.

**Pictures:** Allegra's artwork is not in the public repository. Copy the folder `img` (the .webp files) to `share/frontpage/img` on the hub (the Samba share "share"). The page says so if they are missing.

**Safety:** the page never gets a Home Assistant token. The app talks to Home Assistant and offers the page state, a live event stream, send text, on/off/toggle, brightness, white temperature and scenes for the listed lights, on/off/preset for the listed purifier, and read-only list items and forecast. Only a short list of harmless attributes is passed on.

**Rollback:** stop and uninstall the app. Nothing else changes on the hub.
