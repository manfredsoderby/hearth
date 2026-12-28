# Take back

| Say | She does |
| --- | --- |
| "undo" / "undo that" / "take that back" | names what her last request changed (up to ten minutes back) and asks. "Allegra, yes undo it" does it. |
| "stop everything" | stops ringing and playing at once, then names what is set for later (wake-up, alarms, timers, reminders) and asks. "Allegra, yes cancel them" cancels those. |
| "good" / "wrong" / "that was wrong" | stores the verdict with the request and her reply in `/share/allegra-journal/feedback.jsonl`. |

Needs the automation that `python voice.py` prints.

Undo covers lights, switches, the purifier, covers, music and volume, alarms, wake-ups, timers, reminders, the
shopping and wanted-features lists, and hands a calendar entry to the Calendar app. It only knows changes made since
the app last started. It does not cancel the hub's built-in named countdown timers, and neither does "stop
everything". "Stop everything" never changes lights and leaves the saved jobs in the Inbox alone.
