# Screensaver photos

Photos for the Hearth TV screensaver, from one Unsplash collection.

## Set up
1. In the Unsplash developer dashboard, open your app and copy its **Access Key**. The Secret Key is not used.
2. Here: **Configuration** → paste the Access Key into `access_key`, and the collection's link (for example `https://unsplash.com/collections/abc123/name`) into `collection` → **Save** → restart the app.
3. Open the sidebar page **Screensaver**: it shows the status and the credits.

The key stays in this app's settings on the hub. It is never sent to the TV or written to the log.

## Settings
- `refresh_hours`: how often the collection is read (default 24).
- `max_photos`: how many photos to keep (landscape only; Unsplash+ photos are left out).
- `seconds_per_photo`, `fade_seconds`: how long each photo shows and how long the fade takes.
- `fit`: `fill` fills the screen (Unsplash's own crop to 16:9), `fit` shows the whole photo with black bars.

## Unsplash rules followed
Images load straight from Unsplash (hotlink). Every photo shows "Photo by NAME on Unsplash". One download ping per photo, when it joins the set. Never more than 40 API requests an hour (the demo limit is 50).

## Network
Port 8098 on the home network: `/` the screensaver page, `/photos.json` the public photo list, `/credits` the credits. No secret is served.
