# Phrasebook

A record of every request Home Assistant couldn't handle by itself and passed to Claude. It shows which wordings the hub misses, and it is the material for new local rules, test phrasings and, later, training data.

**One line per request** in `requests-YYYY-MM-DD.jsonl`:

| Field | What |
| --- | --- |
| time | when the request was made |
| request | the words as speech-to-text heard them (or as typed) |
| started_by_person | true for a voice or typed Assist request, false for automations, empty if unknown |
| actions | the home actions Claude ran: tool name and arguments |
| results | what each action returned (shortened) |
| reply | Claude's answer (shortened) |

Requests the hub handled locally are not recorded.

**Where:** `/share/phrasebook-hub` on the hub (since 0.2.0). Nothing is sent to the Mac. A `folder` setting that points into the Mac share (`macshare/...`, the old default) is read as the hub folder; old files on the Mac are left alone.

**Reading:** open the app's page (Home Assistant login, no network port). `api/days` lists the days, `api/day/YYYY-MM-DD` gives one day's lines; a DELETE request to the same address removes that day's file (admin login only, 0.2.1). Claude reads them when asked and moves what is needed, for example into the bug and feature lists.

**How long:** files older than `keep_days` (default 90) are deleted, but only after the Mac has confirmed it pulled them (marker `/share/.received/phrasebook-hub.txt`, written by the pull script). With no confirmation, files stay until three times `keep_days`, then go anyway so the disk cannot fill. Delete the folder at any time to start over.

**Privacy:** the data stays in the apartment and is never published (the Hearth repository holds code only).
