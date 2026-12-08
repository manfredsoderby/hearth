# Voice ID

Tells who is speaking to Allegra. It sits between Home Assistant and the real
speech-to-text app (Whisper/Parakeet).

## Modes
- **listen** (normal): the audio goes to the real speech-to-text unchanged and as it
  arrives. After the words are sent, the voice is compared with the voiceprints.
  The result goes to `ids-YYYY-MM-DD.jsonl`: time, best match, scores, seconds.
  No words and no audio are stored. Nobody is blocked.
- **record**: each request is saved as a WAV for `record_speaker`, and Allegra
  does nothing (empty words). After `record_samples` it goes back to listen and
  builds the voiceprint.

## Files
`folder` (default `macshare/voiceid` = the Mac's ~/HubBackups/voiceid):
`voices/<name>/sample-NNN.wav` and the `ids-*.jsonl` logs. If the Mac is not
reachable, `/share/voiceid-hub` is used.

## Use
1. Install and start. In Home Assistant add the Wyoming integration: host
   `2cc80adb-voiceid`, port `10350`.
2. In the Allegra pipeline, set speech-to-text to Voice ID.
3. To undo: set speech-to-text back to faster-whisper.

Model: ECAPA-TDNN (SpeechBrain, VoxCeleb), CPU. About 0.2-0.7 s per request,
after the words are sent.

## Speaker for Allegra (0.2.0)

In listen mode the match runs at the same time as the speech-to-text. The words wait at most 0.5 s for it. The result goes to `sensor.voice_id_speaker` (state: the name or `unknown`; attributes: scores, seconds, identified) before the words are sent, so Allegra's prompt can read who asked. If the match is late, the sensor says `unknown` for that request and the real result follows.

Recording is safe across restarts: samples already in `voices/<name>/` count. To record a person again, delete their folder or raise `record_samples`.

## Margin (0.2.1)

A name is given only when the best score is at least `threshold` and beats the next person by at least 0.15. This lets the threshold be lower for short requests without mixing up the two of you.

## Mac asleep (0.2.2)

The speaker log goes to the Mac share (`folder`). When the Mac sleeps, a write there hangs about 20 s. Until 0.2.1 that held up the words of every request (7-8 Dec: 21-35 s waits). From 0.2.2 the log is written in a separate thread, never in the request path. If the Mac folder fails, records go to `/share/voiceid-hub` on the hub, and the Mac folder is tried again after 2 minutes. Each request logs one timing line (connect, words, speaker wait, reply) so any later delay shows where it is.

Known limit: voiceprints are still read from the Mac folder at start-up. Restart Voice ID only while the Mac is awake.
