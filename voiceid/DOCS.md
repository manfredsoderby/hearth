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
