# Vera

Allegra's voice. Runs Kyutai's Pocket TTS on the hub, with the "Vera" voice, and offers it to
Home Assistant as a Wyoming text-to-speech service. Everything runs locally; no text or audio leaves the hub.

## Setup
1. Start the app. The first start takes about 20 seconds while the model loads.
2. Settings > Devices & services: Vera appears under Discovered (Wyoming Protocol). Click Configure.
   If it doesn't appear, add Wyoming Protocol by hand: host `local-vera`, port `10210`.
3. Settings > Voice assistants > Allegra: set Text-to-speech to Vera.

## Options
- **voice**: `new` (made from cleaned recordings of the original speaker, chosen 29 Nov 2026) or `original` (Kyutai's preset).
- **level**: evens out loudness and tames the loud start of sentences.
- **int8**: faster speech generation (about 1.7x) at a possible small cost in voice quality.
- **say_unheard** (off): when a reply starts with "I didn't quite catch that", she stays quiet instead of saying it. Turn on to hear it again.
- **temperature**: how lively the voice is (0.7 normal).
- **calm_temperature**: used for short confirmations like timers (0.5).

## Text normalising
Before speaking, numbers, times, money, temperatures and units are turned into words ("-3°C" becomes "minus three degrees"), and markdown, emoji and stray symbols are removed. This covers Claude's replies and Home Assistant's own.

## Logs and timings
Every reply is logged on the Log tab, and one line per reply is written to `timings.csv`
in the app's data folder (time to first sound, length, speed).

## Credits
Text-to-speech: Pocket TTS by Kyutai (MIT). Voice: derived from the CSTR VCTK Corpus 0.92 (speaker p229),
University of Edinburgh, CC BY 4.0, via Kyutai Pocket TTS (CC BY 4.0). Generated speech, not a real person speaking.

**CPU cores** (`cpu_cores`, empty by default): keep Vera on chosen cores, for example `4,5`, so a local model can have the others. It changes speed only, never how she sounds. One core makes her noticeably slower than two.
