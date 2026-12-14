# Inbox

Allegra's job inbox. You say "Allegra, remember this for a job: find a cheaper electricity tariff", she answers "Saved as job 1.", and the request waits in a queue until a worker (a thread, a script, an AI model) does it and drops the result in a folder.

The app does **not** do the jobs itself. It keeps the queue honest and gives workers a tiny, fixed interface (below).

## What she understands
| Say | She does |
| --- | --- |
| "remember this for a job: ..." / "save that as a job to ..." / "new job: ..." / "add ... to the job inbox" | saves it, says "Saved as job N." |
| "remember this for a job" (nothing after) | asks "Okay, what is the job?" and saves your next sentence (within `wait_seconds`; "never mind" drops it) |
| "what jobs are waiting?" / "do we have any jobs?" | "Jobs: 2 waiting, 1 done. The list is in the jobs note." |
| "is job 3 done?" | "Job 3 is done. The result is in the results folder." |
| "cancel the last job" / "cancel job 3" | cancels it |

Anything else is ignored by the inbox (it answers `handled: false`), so it never gets in the way.

## Two ways to connect her voice
1. **Through the Router app** (job 5): Router 0.2.0 has an `inbox` stage that asks this app first, before the hub's own agent. Only works once the router is wired into the voice pipeline (see Router's page).
2. **Today, without the router**: a Home Assistant sentence automation. The hub's own agent handles the phrase locally, so Claude is not called. Add to `configuration.yaml` (then restart) and create the automation:
```yaml
rest_command:
  allegra_inbox:
    url: "http://2cc80adb-inbox:8099/api/say"
    method: post
    content_type: application/json
    payload: '{"text": {{ text | tojson }}, "by": "voice"}'
```
```yaml
alias: Allegra job inbox
triggers:
  - trigger: conversation
    command:
      - "remember this for a job {job}"
      - "save that as a job {job}"
      - "new job {job}"
      - "what jobs are waiting"
      - "cancel the last job"
actions:
  - action: rest_command.allegra_inbox
    data:
      text: "{{ trigger.sentence }}"
    response_variable: reply
  - set_conversation_response: "{{ reply.content.answer | default('Sorry, the job inbox did not answer.') }}"
```
(Check once that Home Assistant can reach the app by its name `2cc80adb-inbox`; the same name pattern the Router uses for SearXNG.)

## The files (Samba share `share/allegra-inbox/`)
```
jobs.md              the whole inbox as one note, for the phone: waiting, being worked on, done
pending/0007.json    a job that is waiting or being worked on
results/0007/        where the worker puts the result
done/0007.json       the job once it is done or cancelled
```
`pending/0007.json`:
```json
{"id": "0007", "text": "find a cheaper electricity tariff", "created": "2026-12-11T19:05:00+01:00",
 "by": "voice", "status": "waiting"}
```

## For whoever does the jobs (the worker interface)
Four steps. Nothing else is required, and any tool that can read and write files can be a worker.

1. **Look for work:** files in `pending/` whose `status` is `waiting` (or `GET http://2cc80adb-inbox:8099/api/jobs?status=waiting`).
2. **Claim it** (optional, stops two workers taking the same job): `POST /api/jobs/0007/claim` with `{"worker": "my-name"}`. The job becomes `working`. A `409` means someone else has it.
3. **Do it.**
4. **Hand in the result:** put one or more files in `results/0007/` (a `.md` note is best). When a file has stopped changing for a few seconds, the job moves to `done/` and the note and journal update. Or `POST /api/jobs/0007/result` with `{"text": "the answer"}`, which writes `results/0007/result.md`.
   Files ending `.tmp`, `.part`, `.swp` or starting with `.` are ignored, so write big files under a temporary name and rename them when finished.

All endpoints (on the hub's internal network, plus the app's own page through Home Assistant):
| | |
| --- | --- |
| `POST /say` `{"text", "execute"}` | one sentence; `{"handled": true, "answer": ...}` or `{"handled": false}`. `execute: false` only checks, saves nothing |
| `POST /api/jobs` `{"text", "by"}` | add a job (for scripts) |
| `GET /api/jobs?status=waiting\|working\|done\|cancelled\|open` | list |
| `GET /api/jobs/<id>` | one job |
| `POST /api/jobs/<id>/claim` `{"worker"}` · `/result` `{"text"}` · `/cancel` | as above |

**Example worker instruction for an AI model** (adapt to the tool you use): "Read `/share/allegra-inbox/pending/`. Take the oldest job with status waiting, claim it, do what `text` asks, write the answer as a Markdown note in `results/<id>/answer.md`, then stop."

## The journal
Saving, picking up, finishing and cancelling fire the `allegra_journal` event (`by: inbox`), for example `Inbox: saved job 7` with the words in the "why" column. They show up in the Journal app's file and sensor. Turn off with `journal: false`.

## Options
| Option | Default | Meaning |
| --- | --- | --- |
| folder | allegra-inbox | folder under /share |
| journal | true | send events to the action journal |
| wait_seconds | 30 | how long "what is the job?" waits for your next sentence |
| scan_seconds | 5 | how often it looks for new result files |

**Privacy:** everything stays on the hub. The job text is only as private as the worker you choose; an AI-model worker sends it to that model.
**Rollback:** stop the app. The files stay; delete `/share/allegra-inbox` if you like.

## Handoff to Claude (0.2.0)

- Every new job is **proposed**. Nothing goes to Claude until you press approve on the app's page.
- A request the hub answers with an error is proposed automatically (`capture_failures`). "Send that to Claude" proposes the last request.
- Before a job is stored, names (the `person.` entities and `names`), emails, links, addresses and long numbers are replaced. A sentence with a private phrase or blocked word is not stored. A word list cannot catch health, money or relationship matters said in ordinary words, so read each job before you approve it.
- Approved jobs go to the Claude AI Task, one at a time, only while `sensor.hearth_breaker_budget` has room. Claude only proposes; it changes nothing.
- The journal gets the job number, never its text.

**Rollback:** stop the app, delete its automations and `/share/allegra-inbox`, and reinstall Breaker 0.1.0 from the previous commit if wanted.
