# Metrics

Read-only metrics for the home, written to a folder every minute.

## What it reads
- **Assist runs:** for every request, how long each step took: speech-to-text, Claude's first words, and how long you waited after you stopped talking. Also whether the hub handled it alone or sent it to Claude, which tools were used, and any error code. **No words are copied:** not what was said, not the reply, not tool arguments. Only timings, counts and codes.
- **Warnings and errors** from Home Assistant's log (the latest 50).
- **Devices and sensors:** state, unit, last change, and which are unavailable. People and locations are left out.
- **Apps and versions** of Home Assistant, the OS and the installed apps.

## What it writes
- `report.json`: the latest snapshot, plus the last 24 hours in figures and in plain words.
- `runs.jsonl`: one line per Assist run, kept for `keep_days` days.

A copy is always kept in the app's own folder, so nothing is lost while the shared folder is unreachable.

## It changes nothing
HTTP requests are GET only, and only four read commands are sent to Home Assistant (the Assist pipeline list, its debug runs, and the log). Anything else is refused in the code before it is sent. The Supervisor access uses the lowest role, which can only read.

## Writing to a computer on the network
1. **Settings → System → Storage → Add network storage.** Name it (e.g. `mac`), choose usage **Share**, and point it at the shared folder.
2. Set **folder** on the Configuration tab to `<name>/metrics` (e.g. `mac/metrics`).

Without a network folder, the report goes to the hub's own `/share/metrics`.

## Options
| Option | Default | Meaning |
|---|---|---|
| folder | metrics | Folder under /share to write to |
| interval_seconds | 60 | How often to read (Home Assistant keeps only the last 10 runs per assistant, so keep this short) |
| keep_days | 30 | How long run timings are kept |
| log_level | info | |
