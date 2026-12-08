# Metrics

Read-only metrics for the home, written to a folder every minute.

## What it reads
- **Assist runs:** for every request, how long each step took: speech-to-text, Claude's first words, and how long you waited after you stopped talking. Also whether the hub handled it alone or sent it to Claude, which tools were used, and any error code. **No words are copied:** not what was said, not the reply, not tool arguments. Only timings, counts and codes.
- **Warnings and errors** from Home Assistant's log (the latest 50).
- **Devices and sensors:** state, unit, last change, and which are unavailable. People and locations are left out.
- **Apps and versions** of Home Assistant, the OS and the installed apps.
- **The hub's own hardware:** processor use, memory, load, temperature and disk, read straight from the kernel's counters once a minute. No Home Assistant integration is used and nothing is stored in Home Assistant's database. Metrics also reports its own processor and memory use.
- **Devices in one place:** every device with its area, whether it is online, its signal strength where it reports one, and its readings.

## What it writes
- `report.json`: the latest snapshot, plus the last 24 hours in figures and in plain words.
- `runs.jsonl`: one line per Assist run, kept for `keep_days` days.
- `hardware-YYYY-MM-DD.csv`: one line a minute with the hub's processor, memory, load, hottest temperature, disk and Metrics' own use; one file per day, kept for `keep_days` days.

A copy is always kept in the app's own folder, so nothing is lost while the shared folder is unreachable.

## It changes nothing
HTTP requests are GET only, and only read commands are sent to Home Assistant (the Assist pipeline list and its debug runs, the log, and the device, entity and area lists). Anything else is refused in the code before it is sent. The Supervisor access uses the lowest role, which can only read.

## Where it is kept
Everything stays on the hub (since 0.3.0): the app's own folder is the source, and a copy goes to `/share/metrics-hub` (reachable through the hub's Samba `share`). Nothing is written to the Mac, so a sleeping Mac cannot stall the app or leave gaps. A `folder` setting that points into the Mac share (`macshare/...`, the old default) is read as `metrics-hub`.

## For other software (0.3.0)

The app serves the latest data read-only on port 8099 inside the hub (no network port is opened to the home network):

| Address | Content |
|---|---|
| `http://2cc80adb-metrics:8099/report.json` | the latest snapshot and 24-hour figures |
| `http://2cc80adb-metrics:8099/runs.jsonl` | one line per Assist run |
| `http://2cc80adb-metrics:8099/hardware-YYYY-MM-DD.csv` | hub hardware, one line a minute |
| `http://2cc80adb-metrics:8099/` | list of files |

The same page opens from the app's page in Home Assistant (login needed).

## Options
| Option | Default | Meaning |
|---|---|---|
| folder | metrics | Folder under /share to write to |
| interval_seconds | 60 | How often to read (Home Assistant keeps only the last 10 runs per assistant, so keep this short) |
| keep_days | 30 | How long run timings are kept |
| log_level | info | |

**Old files (0.3.1):** daily hardware files and runs older than the keep time are removed only after the Mac confirmed them (marker `/share/.received/metrics-hub.txt`); with no confirmation they stay until three times the keep time.
