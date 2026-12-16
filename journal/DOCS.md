# Journal

Allegra's action journal. Every action she takes and every reply she gives is written with the time, what, and why. Her prompt shows a short window of the newest lines, and she can look further back when asked. So when you ask "did you turn off the hall light?", she can see that she did, and she stops denying it.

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

**The prompt.** The app sets `sensor.allegra_journal`: state = time of the last line, attribute `recent` = the last `recent_lines` lines, oldest first (and `last_said`). Add this to the Claude prompt (Settings → Voice assistants → Allegra → conversation agent → Instructions):

```
Your action journal: the last things you did in this home, oldest first, one per line (time | by | what | why).
"local" lines are actions you took through the hub's fast local path; they are yours too.
These lines are true. If someone asks whether you did something listed here, say yes and say what you did and when.
Never deny an action in this list. If an action is not in the list and not in this chat, say you don't see it, rather than no.
{{ state_attr('sensor.allegra_journal', 'recent') or 'nothing yet' }}
The last thing you said, of any kind: {{ state_attr('sensor.allegra_journal', 'last_said') or 'nothing yet' }}
These are only the newest 5 lines. For ANY question about something you did, said or were asked earlier ("what did you do an hour ago", "what did I ask yesterday", "did you ..."), call the look_back tool first: give words to search for and the time (hours back, or since/until in local time). Answer from what it returns. Do not guess, and do not deny without looking.
```

**Version 0.2.0: what is stored, what she sees**

| Store | File | Holds | Size cap |
| --- | --- | --- | --- |
| Her journal | `journal.txt` | actions, her replies (local and Claude), failures, event lines. Read-only lookups (time, weather, states) are left out. | newest `keep_lines` (10000) |
| Analysis store | `conversations.jsonl` (+ `conversations.1.jsonl`) | **every** request and reply, one JSON line each: time, voice or text, path (`local` or `claude`), agent, reply, response type, ok, outcome, milliseconds | rotated at `archive_mb` (4 MB), so at most 2 x 4 MB |

- **Her window:** `sensor.allegra_journal` attribute `recent` = the newest `recent_lines` (5) lines, cut to at most `recent_chars` (1200) characters. The attribute `last_said` is her newest reply of any kind, lookups included, so "what did you just say?" always has an answer. The sensor also shows `chars`, the size of the window now. The window is sent on every Claude call; roughly 4 characters make a token (an estimate, not a tokenizer count).
- **Look back:** fire the event `allegra_journal_lookup` with `query` (words; all must appear, else the best partial matches), a time as `hours` (last N hours) or `since` / `until` (local time `YYYY-MM-DD HH:MM`), and `limit` (default 8, max 20). It searches every stored request and reply plus Claude's tool calls and other apps' lines. The answer appears in `sensor.allegra_journal_lookup`, attribute `result`: lines with time, what was asked, her answer, FAILED where it failed (oldest first). Script and tool text: see `look-back.yaml` in this folder.
- **Analysis:** copy the two `conversations*.jsonl` files to the Mac and run `python3 analyze.py <folder>` (counts per day, local vs Claude, failures, actions that fell through to Claude, repeated requests, slow replies).
- **Privacy:** a request or reply that holds a `private_phrases` phrase is stored as `[private, not stored]` (the path and result stay, for counting) and never reaches the journal or her prompt.
- **Limit:** runs are read from the Assist pipeline debug list (the last runs of each pipeline, polled every `poll_seconds` and read at once when the Voice PE changes state). A request that does not pass through an Assist pipeline (for example an automation calling the conversation service) shows only its Claude tool calls.

**Size:** the file keeps the newest `keep_lines` lines (default 5000, a few months of normal use). Delete it at any time to start over; the sensor fills again with the next action.

**Privacy:** nothing leaves the hub. The app writes one file under `/share` and one sensor state. The words of requests that changed something are in the file, like in Phrasebook.

**Never written:** a line whose text holds one of `private_phrases` (default: note that, take a note, make a note, remember that, remember this, i put) is dropped before it reaches the file or the prompt. Add your own note phrases, in any language.

**Rollback:** stop the app. Remove the journal lines from the Claude prompt. Delete `/share/allegra-journal` if you like.
