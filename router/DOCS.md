# Router

Decides where each sentence Allegra hears goes. Always the same order, first match wins (the quiz, thumbs, job inbox, notes, timers, reminders and scenes stages only look for their own phrases):

| # | Stage | What it is | Example |
| --- | --- | --- | --- |
| first | **feedback** | The Feedback app (only if installed). "Good" / "wrong" / "that was wrong" rate her last answer and she says "Thanks, noted." or "Sorry about that. I've noted it.". Only exact thumbs phrases, and only when she answered something in the last 3 minutes; otherwise nothing changes. | "wrong" |
| 0 | **inbox** | The Inbox app (only if installed). "Remember this for a job: ..." saves a request for later and answers "Saved as job 7."; also "what jobs are waiting". | "remember this for a job: find a cheaper tariff" |
| 0 | **notes** | The Notes app (only if installed). "Add milk to the shopping list", "note that the boiler needs servicing", "what's on the shopping list". Answers in one line; "take a note" makes her ask "what's the note?" and keeps the microphone open for the answer. Sits before the hub's own agent, so it wins over Home Assistant's own shopping list. | "add milk to the shopping list" |
| 0 | **reminders** | The Reminders app (only if installed). "Remind me to take my pills at 8", "what reminders do I have", "cancel the pills reminder". It is the **first stage of all**: when she has just asked "Have you done it?", your answers ("done", "yes", "I took my pills", "not yet", "in 20 minutes") would mean nothing to any other stage. Sentences longer than 14 words are only sent when they say "remind". "Remind me to call mum" with no time makes her ask "When should I remind you?" and keeps the microphone open. | "remind me to call mum at 6" |
| 0 | **timers** | The Timers app (only if installed). "Start the tea timer", "set a pasta timer for 10 minutes", "how long is left on the tea timer", "cancel the tea timer". Each named timer plays its own Spotify song when it ends. A timer without a name ("set a timer for 5 minutes") is left to the hub's own agent. "Start the tea timer" with no saved length makes her ask "how long?" and keeps the microphone open. | "start the tea timer" |
| 0 | **scenes** | The Scenes app (only if installed). "Movie mode", "start movie mode", "good night", "end movie mode", "what scenes do I have". Sets lights, TV and volume together and answers in a few words. Sits before the hub's own agent, so a scene in the scenes file wins over a Home Assistant scene with the same name; anything that is not one of her scenes carries on. | "movie mode" |
| 0 | **presence** | The Presence app (only if installed). "Who is home", "is Alex home", "where is Sam", "who is in the kitchen", "when did Sam leave", "tell Sam dinner is ready when she gets home" (saved, said once when she arrives), "we have guests" / "the guests have left". Answers in one line; sentences that are not about who is where carry on. Sits right after scenes, before the hub's own agent. | "who is home" |
| 0 | **briefing** | The Briefing app (only if installed). "Give me the briefing", "morning briefing", "what's my day like" make her say the weather, what is in today's calendar and a few headlines; "show the briefing on the TV" puts it on the TV. Sits right after scenes, before the hub's own agent. Never cut short. | "give me the briefing" |
| first | **lessons** | The Lessons app (only if installed). "Summarise the latest paper", "what papers do I have", "key terms", "quiz me on the paper" read a lesson the AI model wrote from a PDF; while a paper quiz runs this stage takes every sentence as an answer ("B", "they clogged", "skip", "stop the quiz"). Sits before the quiz app, so "quiz me on the paper" is a paper quiz and plain "quiz me" is University Challenge. | "summarise the latest paper" |
| first | **reading** | The Reading app (only if installed). "Make a reading list on solid-state batteries", "find me recent papers on X", "read me the reading list", "tell me about number 2", "make a lesson from number 2". Searches arXiv and Semantic Scholar, ranks the papers and saves the list as a note; reads three at a time and keeps the microphone open between them. Only sentences that name a reading list, papers on a topic, or a numbered paper are taken; "yes" and "next" only within two minutes of one of its questions. Waits up to 20 seconds for the Reading app (a slow search is answered with "I'm on it" and announced later), and sits before the quiz app. | "make a reading list on bees" |
| first | **trivia** | The Trivia app (only if installed). "Play University Challenge" starts a quiz, and while it runs this stage takes every sentence before anything else: answers, "pass", "repeat", "stop", "that one was wrong". She keeps the microphone open between questions. Not a quiz request and no game running = nothing changes. | "play university challenge" |
| first | **colourdle** | The Colourdle app (only if installed). "Play Colourdle" starts today's colour; while it runs, every colour name you say is a guess ("rouge", "blue steel"), plus "hint", "my guesses", "give up". Sentences that are not a colour name or a game phrase carry on as normal. Sits right after the quiz. | "play colourdle" |
| first | **pasparet** | The På spåret app (only if installed). "Play På spåret" starts a round of three destinations, one in Sweden, with five clues each (10, 8, 6, 4, 2 points) and then two questions about the city; while it runs, every place you say is a guess ("Vienna", "team one, Vienna" in two-team mode; during the city questions every sentence that is not an obvious command is an answer), plus "next clue", "pass", "repeat the clue", "give up", "stop". Anything that is not a place or a game phrase carries on. Sits after the quiz and the colour game, before Connections. | "play På spåret" |
| first | **connections** | The Connections app (only if installed). "Play Connections" or "play the Connecting Wall" starts a puzzle of sixteen words in four hidden groups; while it runs, four words from the board are a guess ("group: rook, bishop, knight, pawn"), plus "hint", "shuffle", "read the words", "give up", "stop". Anything not about the board carries on. Sits after the quiz and the colour game. | "play connections" |
| first | **sure** | The Validator app (only if installed). "How sure are you?", "are you sure?", "where did you get that?" say how sure she was about her last checked answer, in the last 10 minutes. Nothing checked lately = it carries on (to Claude). | "how sure are you" |
| 1 | **action** | The hub's own local agent. If it understands, it does the thing and answers. | "turn on the kitchen light" |
| 2 | **data** | Things the house already knows: time, date, the action journal ("what did you just do?"), the hub's own answers about the house, and **answers the Cache app remembers** from earlier. | "what time is it" |
| 3 | **search** | A plain factual question, answered from the private SearXNG app. If the Validator app is installed, the answer is first compared with the other sources in the same search result (see below). | "what is the capital of Australia" |
| 4 | **claude** | Everything else, and anything the stages above could not answer. | "tell me a joke" |
| – | **ask** | If the sentence is one odd word or cut off ("turn on the"), she asks one short question and does not guess. | "banana" |

Questions about *me, our, the house, today, the weather, a reminder, why, explain, write, plan...* never go to search; they go to Claude, who has the tools and the context.

## Two modes (Configuration tab → `mode`)

**observe (default, changes nothing in the house; it only fills the answer cache, if installed).** Reads finished Assist runs, like Journal and Phrasebook. For each sentence it records the stage it really took, and for the ones that went to Claude, which cheaper stage the rules say could have answered ("would_have": data, search, action, ask). Run it for a week and read `decisions.jsonl` or the app's page: it tells you how many Claude calls the router would save, and which sentences need a new local rule.

**serve.** The app answers `POST http://2cc80adb-router:8099/route` from other apps on the hub (no published port):

```
POST /route   {"text": "what time is it"}
-> {"stage": "data", "answer": "It's 19:05.", "reason": "the clock", "handled": true, "ms": 4}
```

- `stage` is `action`, `data` or `search`: say `answer`. `ask`: say `question`. `claude`: nothing answered it, pass it on to Claude.
- For `action` the router asks Home Assistant's local agent (`conversation.home_assistant`) to act, so the light really changes.
- `"execute": false` only guesses from the wording and acts on nothing.

## Putting the Router in front of her voice (the voice connector)
Home Assistant's voice pipeline has one agent slot. The Router app now brings a small connector for it, "Allegra Router" (a Home Assistant integration, `agent/`). It sits in that slot and does this for every sentence:

1. asks the Router (`/route`);
2. if the Router answered (action, data, search) or needs to ask a question, she says that (a question keeps the microphone open for your answer);
3. otherwise the sentence goes to your Claude agent, exactly as before, and Claude's answer is handed to `/learn` so the Cache can remember plain facts.

If the Router is stopped, slow, or still in observe mode, everything goes straight to Claude, so her voice never goes quiet. If Claude cannot be reached (for example Breaker switched it off) she says "Sorry, I can't reach my brain right now."

**Install (once)**
1. Update the Router app to 0.4.0 and set `mode: serve`. With `install_agent: true` (default) it copies the connector into Home Assistant's `custom_components/allegra_router` on start and writes a warning to its log.
2. Restart Home Assistant once.
3. Settings, Devices and services, Add integration, "Allegra Router". Pick your Claude agent (not Home Assistant's own agent) and keep the Router address.
4. Settings, Voice assistants: open Allegra's pipeline and set **Conversation agent** to "Allegra Router". (Note the old agent's name to switch back.)

**Switch back:** put the pipeline's conversation agent back to Claude. Nothing else needs undoing.

Things to know:
- Claude does not see sentences the Router answered itself (the time, a light switched), so "and in London?" right after "what time is it" can confuse her. The Journal still records them, and her brain reads the journal.
- Breaker does not see the connector as a Claude agent; it still disables the Anthropic integration when its budget runs dry, and the connector then answers the apology above for anything the Router could not do.
- The Journal and `decisions.jsonl` log every sentence the same way as before (`by: serve`).

## The journal
Every decision fires the `allegra_journal` event (`by: router`, what, why), so it shows up in the Journal app's file and sensor, for example `Router: went to Claude; data could have answered (clock)`. Local actions are not repeated there (Journal already writes them). `journal` option: `all` (default), `actions` (only stage action), `off`.

## Files
`/share/allegra-router/decisions.jsonl`, one line per sentence: time, by (observe/serve), stage, intent, reason, ms, would_have, and the words (turn off with `log_text`). Newest `keep_lines` kept. The app's page (Home Assistant login) shows counts; `api/recent?n=50` the last lines; `api/stats` the counts.

## The answer cache (Cache app)
If the Cache app (job 6) is installed, the data stage asks it last, after the clock and the journal. A plain question she has already answered once ("what is the capital of Australia") is answered from memory: instantly, no search, no Claude. If Cache is not installed or not running, nothing changes.

**Learning.** The Cache decides what may be remembered (nothing personal, nothing that changes by the hour). Router hands it:
- search answers it gave itself (serve mode);
- Claude's answers to plain questions, seen in Assist's finished runs (observe mode). In observe mode the Cache is filled but nothing is served from it yet; the lines with `would_have: data` in decisions.jsonl show what it would have answered.
- anything sent to `POST /learn {"text": "...", "answer": "..."}` on this app (for whatever carries Claude's answer in serve mode).
`learn: false` turns learning off (it can still answer from what it has). Saying "forget that" or "that was wrong" right after an answer makes the Cache drop it.

## Thumbs (Feedback app)
If the Feedback app (job 4) is installed, "good" and "wrong" go to it before anything else (so "wrong" is never taken for a misheard word). To know which answer a thumb is about, Router tells it every answer it gives (stage, intent, reason, how long it took), and every answer Claude gives that reaches `POST /learn`. The app saves the rating together with that decision, so you can see which stage and which rule produced the answers you marked wrong, and asks the Cache to forget a wrong answer (see Feedback's page). In observe mode the same happens from Assist's finished runs: a "wrong" rates the run before it. If Feedback is not installed or not running, nothing changes.

## Short answer first, then "Want to hear more?"
A long spoken answer (more than `short_chars`, default 160 characters) is cut after its first sentence and she adds "Want to hear more?". The microphone stays open. Say "yes", "go on" or "more" and she speaks the rest, once. Say "no" or ask something else and the rest is dropped (it is also dropped after 2 minutes). It applies to search answers, remembered answers, the journal, and Claude's answers (the voice connector sends them to `POST /brief`). It never cuts the clock, actions, notes, timers or the shopping list when you ask to hear it. The cache and the feedback log keep the whole answer. Each cut puts one line in the action journal. If one sentence is very long it is cut at a comma; if it cannot be cut cleanly she says it whole. Turn off with `short_answers: false`.

**Her prompt (optional, makes Claude's own answers better).** Add to her instructions: "Start every answer with one short sentence that answers on its own. Keep the whole answer to three sentences unless asked for more. Do not offer more yourself; the hub does that."

## Checking facts before she says them (Validator app)
If the Validator app is installed, a search answer is compared with the other sources before she speaks it. Router hands the Validator the answer and the whole SearXNG result it came from (no second search), and gets back a score:
- **confirmed** (other sources agree, none disagree): spoken as before, and remembered.
- **probable** (agreed on, but thin or one source disagrees): spoken after "I think this is right, but I'm not certain.", and remembered without the warning.
- **disputed** (the sources disagree): not said as a fact and not remembered; the question goes on to Claude (the Validator's `on_dispute` setting can make her say both answers instead).
Claude's answers that arrive on `POST /learn` (and, in observe mode, Claude's answers seen in Assist's runs) are checked the same way in the background before the Cache may keep them; one the sources contradict is not remembered. The score is also written in decisions.jsonl (`confidence`) and shown in `/route`'s answer. If the Validator is not installed or does not answer within 10 seconds, everything works exactly as before.

## Adding a stage
In `router.py` (the job inbox and the cache are done this way, see `stage_inbox` and `source_cache`):
```python
async def my_stage(router, text, norm):
    hit = lookup(norm)
    if hit:
        return Decision("data", "why", answer=hit, intent="label")
router.add_stage("mine", my_stage, before="search")   # return None = let the next stage try
router.add_data_source(my_source)                     # same idea, inside the data stage
```

## Options
| Option | Default | Meaning |
| --- | --- | --- |
| mode | observe | observe or serve |
| folder | allegra-router | folder under /share |
| satellites | the Voice PE | read its runs the moment it finishes (observe) |
| search_url | http://2cc80adb-searxng:8080 | the SearXNG app (serve) |
| inbox_url | http://2cc80adb-inbox:8099 | the Inbox app (job inbox). Empty = no inbox stage. If the Inbox app is not installed or not running, sentences just carry on to the next stage |
| cache_url | http://2cc80adb-cache:8099 | the Cache app (answer cache). Empty = no cache. If it is not installed or not running, sentences just carry on |
| install_agent | false | copy the voice connector into Home Assistant's `custom_components` (needs a Home Assistant restart the first time and after updates) |
| timers_url | http://2cc80adb-timers:8099 | the Timers app (named timers with songs). Empty = no timers stage. If it is not installed or not running, sentences just carry on |
| reminders_url | http://2cc80adb-reminders:8099 | the Reminders app (reminders that ask again). Empty = no reminders stage. If it is not installed or not running, sentences just carry on |
| scenes_url | http://2cc80adb-scenes:8099 | the Scenes app (movie mode and other scenes). Empty = no scenes stage. If it is not installed or not running, sentences just carry on |
| presence_url | http://2cc80adb-presence:8099 | the Presence app (who is home, messages for later, guest mode). Empty = no presence stage. If it is not installed or not running, sentences just carry on |
| connections_url | http://2cc80adb-connections:8099 | the Connections app (Connections and the Connecting Wall). Empty = no word groups stage. If it is not installed or not running, sentences just carry on |
| briefing_url | http://2cc80adb-briefing:8099 | the Briefing app (daily briefing). Empty = no briefing stage. If it is not installed or not running, sentences just carry on |
| validator_url | http://2cc80adb-validator:8099 | the Validator app. Empty = search answers are spoken and remembered unchecked. If it is not installed or not running, the same |
| pasparet_url | http://2cc80adb-pasparet:8099 | the På spåret app (the geography game). Empty = no På spåret stage. If it is not installed or not running, sentences just carry on |
| lessons_url | http://2cc80adb-lessons:8099 | the Lessons app (paper summaries and quizzes). Empty = no lessons stage. If it is not installed or not running, sentences just carry on |
| reading_url | http://2cc80adb-reading:8099 | the Reading app (reading lists from arXiv and Semantic Scholar). Empty = no reading list stage. If it is not installed or not running, sentences just carry on |
| colourdle_url | http://2cc80adb-colourdle:8099 | the Colourdle app. Empty = no colour game stage. If it is not installed or not running, sentences just carry on |
| trivia_url | http://2cc80adb-trivia:8099 | the Trivia app (University Challenge). Empty = no quiz stage. While a quiz is running this stage sees every sentence first, so answers like "wrong" are answers and not thumbs. If it is not installed or not running, sentences just carry on |
| notes_url | http://2cc80adb-notes:8099 | the Notes app (quick notes and shopping list). Empty = no notes stage. If it is not installed or not running, sentences just carry on |
| feedback_url | http://2cc80adb-feedback:8099 | the Feedback app (thumbs). Empty = no thumbs. If it is not installed or not running, sentences just carry on |
| short_answers | true | long spoken answers: first sentence, then "Want to hear more?" |
| short_chars | 160 | an answer longer than this is cut (80 to 600) |
| learn | true | hand search and Claude answers to the Cache so it can remember them |
| language | en | language for the local agent |
| journal | off | which decisions go to the journal |
| log_text | true | keep the words in decisions.jsonl |
| keep_lines | 20000 | newest lines kept |

**Privacy:** the words stay on the hub. In serve mode a search sends only the question text to SearXNG's engines (see its page).
**Rollback:** stop the app. Delete `/share/allegra-router` if you like.

## Defaults in this version

Observe only: no journal lines, the voice connector is not installed, and `search_url` is empty (web questions go to Claude). A sentence, answer or question holding one of `private_phrases` is never written to the log.
