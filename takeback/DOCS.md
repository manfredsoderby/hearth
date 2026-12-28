# Take back

| Say | She does |
| --- | --- |
| "undo" / "undo that" / "take that back" | names what her last request changed (up to ten minutes back) and asks. "Allegra, yes undo it" does it. |
| "stop everything" | stops ringing and playing at once, then names what is set for later (wake-up, alarms, timers, reminders) and asks. "Allegra, yes cancel them" cancels those. |
| "cancel all timers" | cancels every running countdown: the Timers app's, the speaker's own and timers kept with the alarms. No question. |
| "good" / "wrong" / "that was wrong" | stores the verdict with the request and her reply in `/share/allegra-journal/feedback.jsonl`. |

Needs the automation that `python voice.py` prints.

Undo covers lights, switches, the purifier, covers, music and volume, alarms, wake-ups, timers, reminders, the
shopping and wanted-features lists, and hands a calendar entry to the Calendar app. It only knows changes made since
the app last started. "Stop everything" never changes lights and leaves the saved jobs in the Inbox alone.
