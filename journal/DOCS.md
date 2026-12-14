# Journal

Allegra's action journal. Every action she takes is written to one file with the time, what she did and why, and her prompt shows the last 10 lines. So when you ask "did you turn off the hall light?", she can see that she did, and she stops denying it.

**Why she denied things:** with "prefer handling commands locally" on, the hub's own agent runs most commands, and Claude never sees them. Actions in another conversation (a typed request, an automation, an earlier voice session) are not in her current chat either. The journal puts all of them in one place she reads every turn.

**One line per action** in `/share/allegra-journal/journal.txt` (the Samba share "share", folder `allegra-journal`, readable on the phone):

```
2026-12-11 19:02:13 | local | Turned on the light -> done: Kitchen light | heard "turn on the kitchen light"
2026-12-11 19:04:40 | claude | HassLightSet area=Bedroom, brightness=40 -> done: Bedroom lamp | asked "make the bedroom cosy"
2026-12-11 22:30:00 | automation | Good night: lights off, music stopped | routine "good night"
```

| Column | What |
| --- | --- |
| time | local time of the hub |
| by | `local` (the hub handled it), `claude` (Claude ran a home action), or the name given by the sender of an event |
| what | what was done, and the outcome: `done:` the entities that changed, `FAILED:` the ones that didn't, or `error:` |
| why | the words as heard or typed, or the reason the sender gave |

**Where the lines come from**
1. **local**: Assist runs the hub handled itself and that changed something (response `action_done`). Read from the Assist debug runs, at once when the Voice PE changes state and every `poll_seconds` for typed requests.
2. **claude**: the home actions Claude ran, from the chat logs (same method as Phrasebook). Read-only tools in `skip_tools` (GetLiveContext and the like) are not actions and are left out.
3. **anything else**: fire the event `allegra_journal` with `what`, `why` and `by`. This is the way in for routines, automations and the next Hearth apps (router, job inbox, answer cache). In an automation or script:

```yaml
- event: allegra_journal
  event_data:
    by: routine
    what: "Good night: lights off, music stopped"
    why: 'you said "good night"'
```

From another app, the websocket command `{"type": "fire_event", "event_type": "allegra_journal", "event_data": {...}}` does the same.

**The prompt.** The app sets `sensor.allegra_journal`: state = time of the last line, attribute `recent` = the last `recent_lines` lines, oldest first. Add this to the Claude prompt (Settings → Voice assistants → Allegra → conversation agent → Instructions):

```
Your action journal: the last things you did in this home, oldest first, one per line (time | by | what | why).
"local" lines are actions you took through the hub's fast local path; they are yours too.
These lines are true. If someone asks whether you did something listed here, say yes and say what you did and when.
Never deny an action in this list. If an action is not in the list and not in this chat, say you don't see it, rather than no.
{{ state_attr('sensor.allegra_journal', 'recent') or 'nothing yet' }}
```

**Size:** the file keeps the newest `keep_lines` lines (default 5000, a few months of normal use). Delete it at any time to start over; the sensor fills again with the next action.

**Privacy:** nothing leaves the hub. The app writes one file under `/share` and one sensor state. The words of requests that changed something are in the file, like in Phrasebook.

**Never written:** a line whose text holds one of `private_phrases` (default: note that, take a note, make a note, remember that, remember this, i put) is dropped before it reaches the file or the prompt. Add your own note phrases, in any language.

**Rollback:** stop the app. Remove the journal lines from the Claude prompt. Delete `/share/allegra-journal` if you like.
