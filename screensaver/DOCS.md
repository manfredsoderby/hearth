# Screensaver photos

Photos for the Hearth TV screensaver, from one Unsplash collection.

## Set up
1. In the Unsplash developer dashboard, open your app and copy its **Access Key**. The Secret Key is not used.
2. Here: **Configuration** → paste the Access Key into `access_key`, and the collection's link (for example `https://unsplash.com/collections/abc123/name`) into `collection` → **Save** → restart the app.
3. Open the sidebar page **Screensaver**: it shows the status and the credits.

The key stays in this app's settings on the hub. It is never sent to the TV or written to the log.

## Settings
- `refresh_hours`: how often the collection is read (default 24).
- `photo_lists`: more collections, each `link` with an optional `when`. See "Photo lists" below.
- `max_photos`: how many photos to keep (landscape only; Unsplash+ photos are left out).
- `seconds_per_photo`, `fade_seconds`: how long each photo shows and how long the fade takes.
- `fit`: `fill` fills the screen (Unsplash's own crop to 16:9), `fit` shows the whole photo with black bars.

## Unsplash rules followed
Images load straight from Unsplash (hotlink). Every photo shows "Photo by NAME on Unsplash". One download ping per photo, when it joins the set. Never more than 40 API requests an hour (the demo limit is 50).

## Network
Port 8098 on the home network: `/` the screensaver page, `/photos.json` the public photo list, `/credits` the credits, `/nowplaying.json` + `/art/<id>` what plays now (title, artist, cover, time only), `/card.webp` the card art. No secret is served.

## Now-playing card
- `media_players`: the media players to show (for example the Spotify one). `now_playing`: on/off.
- Card art: upload it on the sidebar page (stays on the hub, in this app's data). The same card is used on the TV home screen and the screensaver.
- The card follows Spotify's design guidelines: cover exactly as given with 8 px corners, play/pause and + only, LISTEN ON SPOTIFY opens the Spotify app on the TV.

## Home menus (TV home page)

To pair a TV: press the cog on the TV home screen and type the code in this app's page in Home Assistant. Unpaired devices cannot switch,
read the shopping list or alarms, or see her latest reply.

The Home wheel holds categories: Lights, Air, Clock, Lists and Today. Each opens its own menu (`/home/menu/<name>`). Switching (`POST /home/act`), the shopping list and alarms need
a paired TV. Lamp and purifier states are shown to anyone. The key travels unencrypted on the home network.

## Allegra moments (TV home page)

The home page (`/home`) asks `allegra.json` once a second while the TV is on. Besides the four state words it carries `events`:
one-off moments (confused, done, sorry, delight, forgetting, gust). The hub derives two itself: **done** (a spoken reply of 2.5 s or less)
and **gust** (rare, only when she is calm in daytime, at most once per 3 hours). Anything else comes in through a small door:

`POST /event` with header `X-Hearth-Key: <event_key>` and a body such as `{"name": "sorry", "sec": 8}`.
Names: `confuse`, `sorry`, `delight`, `forget`, `gust`, `done`. Each has a length cap and a minimum gap, so rare ones stay rare.
With no `event_key` set the door is shut. The key is an app option (password field) and is never served.

**Her words** come from the Phrasebook: the newest line of today's file in `/share/phrasebook-hub` (the replies of requests that went to Claude). Only the reply text is shown, for 30 s, and only if the file changed in the last 25 s. `POST /reply` (same key as `/event`) can also send text.
**Home stats** (`/stats.json`) lists real Home Assistant readings only: temperature, humidity, CO2, particles, air quality sensors, with the time of the last change. No sensors, no rows.

## Photo lists
`collection` (always) and `collection_night` (night) still work. `photo_lists` adds more: each row has a `link` (collection link or id) and a `when`.
`when` can combine, all must hold: `day` or `night` (from the sun, like the night look), hours like `06-11` (06:00 to 10:59), dates like `12-01..12-26` (may wrap the new year), or `christmas` (first Sunday of Advent to 31 December, worked out for each year).
Empty or `always` = no condition. Every minute-of-the-day the most specific lists that are active are mixed: a holiday range counts most, then day/night/hours, then always.
If nothing is active, all lists are used. All lists share one Unsplash request budget (40 an hour). Credits show the photographer for every photo.
