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

**Where:** `/share/macshare/phrasebook` by default (the Mac share). If the Mac is asleep, lines go to `/share/phrasebook-hub` on the hub instead.

**How long:** files older than `keep_days` (default 90) are deleted. Delete the folder at any time to start over.

**Privacy:** the data stays in the apartment and is never published (the Hearth repository holds code only).
