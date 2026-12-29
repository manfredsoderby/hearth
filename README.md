# Hearth

Home Assistant apps for one home.

Published so the hub can install and update them.

| App | What it does |
|---|---|
| [Vera](vera/) | A local text-to-speech voice for Home Assistant's Assist, over the Wyoming protocol. Pocket TTS with a voice made from the VCTK corpus. Streams speech as it is generated and turns numbers, times, money and units into words. |
| [Philips purifier](purifier/) | A local bridge for a Philips air purifier: reads PM2.5, allergen index and filter life, and controls power and presets, over the purifier's own encrypted protocol and MQTT. No cloud. |
| [Metrics](metrics/) | Read-only metrics for the home, every minute: how long each Assist request took and where the time went (no words copied), warnings and errors, devices grouped with their health, the hub's own processor, memory, temperature and disk (from the kernel's counters, no integrations), and app versions, written to a shared folder. Changes nothing. |
| [Phrasebook](phrasebook/) | Records every request the hub passed to Claude (words, actions Claude ran, reply) into daily files kept in the apartment for 90 days, to improve local handling. |
| [Context](context/) | Estimates what Allegra really said when an answer is cut off by the person speaking, and publishes it as one sensor for her next turn. Stays on the hub. |
| [Front page](frontpage/) | Allegra's page inside Home Assistant, in the TV home screen's look: a search bar and category menus (Lights, Air, Listen, Play, Clock, Lists, Today) that each person can keep or remove, and a badge that shows whether a request was handled locally or by Claude. |
| [Voice ID](voiceid/) | Tells who is speaking: a speech-to-text proxy in front of Whisper/Parakeet that logs the speaker match; record mode collects voiceprint samples. Words pass through unchanged. |
| [Sounds](sounds/) | Puts Allegra's sounds (reminder chime; later alarm and timer backups) into Home Assistant's media folder, so announcements work without the Mac. |
| [TV shell](tv-shell/) | Android TV app for the Chromecast with Google TV: one full-screen WebView. v0.0.1 is a graphics test. Not a Home Assistant app. |
| [Screensaver photos](screensaver/) | Photo screensaver for the TV shell: reads one Unsplash collection once a day with a key that stays on the hub, and serves the page and photo list on the home network. Photos load straight from Unsplash with the photographer's credit on screen. |
| [Party games](party/) | Party games on the TV, played from guests' phones: scan a QR code on the home Wi-Fi, nothing to install. Fishbowl, Fake Artist, Get to Know You, and a link to Krillion Puffer Party. No Home Assistant access, nothing leaves the home. |
| [Breaker](breaker/) | Safety stop for Claude's cost: two money budgets (calls a person started, calls nobody started) estimated from token counts; when one runs dry it switches voice to Home Assistant's local agent and disables the Anthropic integration. Local commands keep working. Restart the app to switch Claude back on. |
| [Journal](journal/) | Allegra's action journal: every action she takes (handled on the hub, by Claude, or reported by a routine) is written to one file with time, what and why, and the last 10 lines go to one sensor for her prompt, so she stops denying what she did. Stays on the hub. |
| [Router](router/) | Decides where each sentence goes: the hub's local action, local data, search, then Claude. Starts in observe mode, which only records. |
| [Inbox](inbox/) | Failed requests and saved jobs wait in a scrubbed queue on the hub; a person approves each one and Claude proposes a fix. |
| [Calendar](sharedcal/) | The shared home calendar by voice: add events with repeats, ask what is on and who is free, remove after a question back. Events live in Home Assistant's local calendars, so the phones see and edit them. Stays on the hub. |
| [Take back](takeback/) | "Undo" (names what it will undo and asks first), "stop everything" (asks before cancelling anything set for later) and "good" / "wrong" (stored for tuning), by voice. Stays on the hub. |
| [Clubhouse](clubhouse/) | The household's own page run on the hub, behind the Home Assistant login, sharing one shopping list with Allegra; can be reached from outside through Tailscale Funnel behind its own login. Page and data are imported and stored only on the hub. |

## Install
In Home Assistant: **Settings → Apps → App store → ⋮ → Repositories**, add this repository's URL, then install the app.

## Credits and licences
See [CREDITS.md](CREDITS.md). Our own code is under the MIT licence ([LICENSE](LICENSE)).
