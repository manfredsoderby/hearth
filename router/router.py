"""Router: decides where each sentence Allegra hears goes, always in the same order.

  1. action   the hub's own local agent (lights, timers, scenes ...). If it understands, it does it and answers.
  2. data     things the house already knows: the time, the date, what she just did (the journal), and answers the
              Cache app remembers from earlier (a plain question she has been asked and answered before).
  3. search   a plain factual question ("who wrote ...", "how tall is ...") answered from the private SearXNG.
  4. claude   everything else, and anything the earlier stages could not answer.
  ask         if the sentence is too short or cut off to trust, she asks one short question instead of guessing.

Every decision is one line in decisions.jsonl and one `allegra_journal` event (what, why, by=router), so it shows up
in the action journal.

Two ways it works, both on the hub:
  serve    POST /route {"text": "...", "execute": true} on the app's port. It runs the stages and answers with
           {"stage", "answer"|"question", "reason", "ms"}; stage "claude" means "pass it on to Claude".
  observe  Reads Assist's finished runs (same method as Journal and Phrasebook) and records which stage each
           sentence went to, and for the ones that went to Claude, which stage would have been faster.
           It changes nothing. This is how you check the rules before you switch anything over.

Thumbs: "good" / "wrong" after an answer goes to the Feedback app first (stage `feedback`, before everything else). The
Router tells the Feedback app about every answer it gives (and, through /learn, every answer Claude gives), so the
app knows which answer a thumb is about, and which stage and reason produced it.

Quick notes: "add milk to the shopping list" and "note that the boiler needs servicing" go to the Notes app (stage
`notes`, right after the job inbox and before the hub's own agent, which would otherwise take them). The Notes app
answers; no Notes app, or not about notes = the next stage tries.

Named timers: "start the tea timer", "set a pasta timer for 10 minutes" go to the Timers app (stage `timers`, right after
notes, before the hub's own agent). Each named timer has its own length and one Spotify song that plays when it ends.
A timer without a name ("set a timer for 5 minutes") is not the Timers app's: it carries on to the hub's own agent.

Reminders: "remind me to take my pills at 8" goes to the Reminders app (stage `reminders`, first of all). When it has just
asked "Have you done it?" the stage also takes her answers ("done", "yes", "not yet", "in 20 minutes", "I took my pills"),
which mean nothing on their own to the other stages. Not about a reminder = the next stage tries.

Scenes: "movie mode", "good night" and the phrases written in the scenes file go to the Scenes app (stage `scenes`,
right after timers, before the hub's own agent). The Scenes app sets the lights, TV and volume together and answers.
Not one of its scenes = the next stage tries.

Presence: "who is home", "where is Sam", "who is in the kitchen", "tell Sam ... when she gets home", "we have guests" go to the
Presence app (stage `presence`, right after scenes, before the hub's own agent). Not about who is where = the next stage tries.

Daily briefing: "give me the briefing", "what's my day like" and "show the briefing on the TV" go to the Briefing app (stage
`briefing`, right after scenes, before the hub's own agent). It answers with the weather, today's calendar and a few headlines.

Short answers: a long spoken answer from search, the Cache or Claude is cut after its first sentence, followed by "Want to
hear more?". The rest is kept for two minutes; "yes" / "go on" / "more" speaks it (stage `more`, first of all), "no" or
anything else drops it. Short acknowledgements (lights, notes, timers) and the clock are never cut. `short_answers: false`
turns it off. POST /brief {"text", "answer"} does the same cut for the voice connector, which uses it for Claude's answers.

Source validator: before a search answer is spoken (and before Claude's answer is remembered), the Validator app compares it
with the other sources in the same search result and gives it a confidence score. Confirmed: spoken as before. Probable:
spoken after a short warning ("I think this is right, but I'm not certain."). Disputed: not said as a fact, and not
remembered; the question goes on to Claude. "How sure are you?" (stage `sure`, after ask) tells the score of the last check.
No Validator app or any trouble with it = the answer is spoken and remembered exactly as before.

Learning: when a plain factual question is answered by search (serve mode) or by Claude (seen in Assist's runs, observe
mode), the answer is handed to the Cache app, which decides if it may be remembered. `learn: false` turns that off.

New stages (job inbox, answer cache ...) are one function each: `async def stage(router, text, norm) -> Decision | None`
added with `router.add_stage(name, fn, before="search")`. Return None to let the next stage try.
"""
import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime
from pathlib import Path

import aiohttp
from aiohttp import web

log = logging.getLogger("router")

EVENT = "allegra_journal"
JOURNAL_SENSOR = "sensor.allegra_journal"
LOCAL_AGENT = "conversation.home_assistant"
STAGE_ORDER = ("action", "data", "search", "claude")


def parse_ts(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def normalize(text):
    """lower case, no punctuation, no filler words at the ends: 'Allegra, turn on the light please!' -> 'turn on the light'"""
    t = re.sub(r"[^\w\s'%:.-]", " ", (text or "").lower())
    t = re.sub(r"(?<!\d)[.:-]|[.:-](?!\d)", " ", t)
    t = " ".join(t.split())
    t = re.sub(r"^(hey |ok |okay )?allegra\b[, ]*", "", t)
    t = re.sub(r"\b(please|allegra|thanks|thank you)$", "", t).strip()
    t = re.sub(r"^(please|could you|can you|would you|will you)\s+", "", t)
    return t.strip()


@dataclass
class Decision:
    stage: str                 # action | data | search | claude | ask
    reason: str                # why this stage, in plain words
    answer: str = ""           # what to say (action, data, search)
    question: str = ""         # what to ask (ask)
    intent: str = ""           # short label, e.g. "clock", "wikipedia"
    source: str = ""           # where an answer came from
    handled: bool = True       # False: nothing answered it yet (stage claude, or a dry guess)
    offer_more: bool = False   # the answer was cut short and ends with "Want to hear more?": keep the mic open
    confidence: "int | None" = None   # 0-100 from the Validator, when it checked the answer
    ms: int = 0
    text: str = field(default="", repr=False)

    def public(self):
        d = asdict(self)
        d.pop("text")
        return {k: v for k, v in d.items() if v not in ("", None)} | {"stage": self.stage, "handled": self.handled}


# ---------------------------------------------------------------------------------------------------
# Rules (plain data, easy to extend)
# ---------------------------------------------------------------------------------------------------
# Words that make a sentence a command for the hub (used only to guess in dry mode and to word the reason).
COMMAND_WORDS = re.compile(
    r"^(turn|switch|set|dim|brighten|open|close|lock|unlock|start|stop|pause|resume|play|skip|next|previous|mute|"
    r"unmute|raise|lower|increase|decrease|make|toggle|cancel|shut|activate|run|cast|volume)\b")

# One short word is fine on its own; any other single word is probably misheard.
SHORT_OK = {"stop", "pause", "play", "resume", "next", "previous", "yes", "no", "cancel", "louder", "quieter",
            "mute", "unmute", "okay", "ok", "thanks", "hello", "hi", "snooze", "skip", "repeat", "more"}
DANGLING = {"the", "a", "an", "to", "and", "or", "my", "of", "for", "with", "your", "our"}

# What a factual question looks like, and what makes it Claude's (personal, in the house, opinion, or a task).
FACT_SHAPE = re.compile(
    r"^(who (is|was|are|were|wrote|won|invented|discovered|painted|directed|founded)|"
    r"what (is|are|was|were) (the |a |an )?(capital|population|currency|meaning|definition|difference|height|distance|"
    r"speed|boiling|melting|area|largest|smallest|tallest|longest|oldest)|what's the (capital|population|currency|"
    r"meaning|definition|height|distance|speed)|when (was|is|did|were)|where (is|was|are|were)|"
    r"how (many|much|old|tall|far|long|big|high|deep|fast|heavy|wide) |"
    r"tell me about |define |capital of |population of |latest news (on|about) |what does .+ mean$)")
NOT_FOR_SEARCH = re.compile(
    r"\b(my|mine|our|ours|me|we|i|home|house|apartment|room|kitchen|bedroom|bathroom|living|garage|garden|light|"
    r"lights|lamp|heating|temperature|weather|calendar|timer|alarm|reminder|remind|music|song|playlist|tv|volume|"
    r"should|recommend|suggest|explain|why|write|plan|compare|opinion|think|joke|story|translate|summari[sz]e|"
    r"today|tonight|tomorrow|yesterday|here|your|you)\b")

CLOCK = re.compile(r"^(what('s| is)( the)? (current )?time( is it)?( now)?|what time is it( now)?|the time|time now)$")
DATE = re.compile(r"^(what('s| is)( the)? (date|day)( is it)?( today)?|what day is it( today)?|what('s| is) today's date|"
                  r"what day of the week is it|what('s| is) today)$")
RECENT = re.compile(r"^(what (did|have) you (just )?(do|done)( just now| lately| recently)?|what have you been doing|"
                    r"what was the last thing you did|did you just do something)$")


# "forget that" / "that was wrong": tells the Cache to drop the answer she just gave (the Cache has the same rule).
FORGET = re.compile(r"^(forget (that|it|this)( answer)?|(that|this|the) (answer )?(was|is) (wrong|not right|incorrect|"
                    r"not correct|bad)|(that's|that is|that wasn't|that isn't) (wrong|right|correct|not right|not correct|"
                    r"incorrect)|wrong answer|that was wrong|that's wrong)$")


async def stage_ask(router, text, norm):
    """Wrong-word recovery: too short or cut off to trust, so ask once instead of guessing."""
    words = norm.split()
    if not words:
        return Decision("ask", "nothing was heard", question="Sorry, I didn't catch that. What should I do?",
                        intent="empty", handled=True)
    if len(words) == 1 and words[0] not in SHORT_OK:
        return Decision("ask", f'one word, "{words[0]}", that is not a command on its own',
                        question=f"Sorry, did you say {words[0]}? What should I do with it?", intent="one-word")
    if len(words) >= 2 and words[-1] in DANGLING:
        return Decision("ask", "the sentence ends in the middle", question="Sorry, I lost the end. Say that again?",
                        intent="cut-off")
    return None


# A cheap look before asking the Feedback app: short, and with a word a rating would have. The app decides.
THUMBS_HINT = re.compile(r"\b(good|great|right|correct|perfect|wrong|incorrect|bad|true|thumbs|done)\b")


def maybe_thumbs(norm):
    return 0 < len(norm.split()) <= 6 and bool(THUMBS_HINT.search(norm))


async def stage_feedback(router, text, norm):
    """Question log with thumbs: "good" / "wrong" rates her last answer. No Feedback app, nothing to rate or any trouble
    = not a rating, the next stage tries."""
    if not router.feedback_url or router.session is None or not maybe_thumbs(norm):
        return None
    res = await router.feedback_call("say", {"text": text, "execute": router.execute})
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("data", res.get("reason") or "a rating of her last answer", answer=res["answer"],
                        intent=res.get("intent") or "thumbs", source="feedback")
    if res.get("would_answer"):        # observe / dry run: it would have been a rating, nothing was saved
        return Decision("data", res.get("reason") or "a rating of her last answer (not saved)",
                        intent=res.get("intent") or "thumbs", source="feedback", handled=False)
    return None


async def stage_inbox(router, text, norm):
    """Job inbox: "remember this for a job: ..." saves a request for later. Asks the Inbox app; no answer = not about jobs."""
    if not router.inbox_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.inbox_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=3)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Job inbox not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("data", res.get("reason") or "the job inbox", answer=res["answer"],
                        intent=res.get("intent") or "inbox", source="job inbox")
    if res.get("intent"):       # observe / dry run: it would have been the inbox, nothing was saved
        return Decision("data", res.get("reason") or "looks like a job request (not executed)", intent=res["intent"],
                        source="job inbox", handled=False)
    return None


async def stage_notes(router, text, norm):
    """Quick notes and lists: "add milk to the shopping list", "note that the boiler needs servicing". Asks the Notes app;
    no answer = not about notes or lists. When she needs one more sentence ("what's the note?") it is an `ask`, so the
    microphone stays open for it."""
    if not router.notes_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.notes_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=3)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Notes not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "needs one more sentence", question=res["answer"],
                            intent=res.get("intent") or "notes-ask", source="notes")
        return Decision("data", res.get("reason") or "quick notes and lists", answer=res["answer"],
                        intent=res.get("intent") or "notes", source="notes")
    if res.get("intent"):       # observe / dry run: it would have been the notes, nothing was saved
        return Decision("data", res.get("reason") or "looks like a note or a list (not executed)", intent=res["intent"],
                        source="notes", handled=False)
    return None


async def stage_timers(router, text, norm):
    """Named timers: "start the tea timer", "set a pasta timer for 10 minutes", "how long is left on the tea timer". Asks the
    Timers app; no answer = not a named timer (a timer without a name stays with the hub's own agent). When she needs one
    more sentence ("how long?") it is an `ask`, so the microphone stays open for it."""
    if not router.timers_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.timers_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=3)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Timers not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "needs one more sentence", question=res["answer"],
                            intent=res.get("intent") or "timer-ask", source="timers")
        return Decision("action", res.get("reason") or "named timer", answer=res["answer"],
                        intent=res.get("intent") or "timer", source="timers")
    if res.get("intent"):       # observe / dry run: it would have been a timer, nothing was started
        return Decision("action", res.get("reason") or "looks like a named timer (not executed)", intent=res["intent"],
                        source="timers", handled=False)
    return None


async def stage_reminders(router, text, norm):
    """Reminders with follow-up: "remind me to take my pills at 8", and the answers to her asking again ("done", "not yet",
    "I took my pills"). First of all, because "yes" and "done" mean nothing on their own: only the Reminders app knows whether
    she just asked about something. Long sentences are only looked at when they say "remind". No answer = not a reminder."""
    if not router.reminders_url or router.session is None:
        return None
    if len(norm.split()) > 14 and "remind" not in norm:
        return None
    try:
        async with router.session.post(f"{router.reminders_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=3)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Reminders not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "needs one more sentence", question=res["answer"],
                            intent=res.get("intent") or "reminder-ask", source="reminders")
        return Decision("action", res.get("reason") or "reminder", answer=res["answer"],
                        intent=res.get("intent") or "reminder", source="reminders")
    if res.get("intent"):       # observe / dry run: it would have been a reminder, nothing was saved
        return Decision("action", res.get("reason") or "looks like a reminder (not executed)", intent=res["intent"],
                        source="reminders", handled=False)
    return None


async def stage_scenes(router, text, norm):
    """Scene commands: "movie mode", "end movie mode", "what scenes do I have". Asks the Scenes app; no answer = not one of
    her scenes, and the sentence carries on (to the hub's own agent, which may know a scene of its own)."""
    if not router.scenes_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.scenes_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Scenes not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("action", res.get("reason") or "scene command", answer=res["answer"],
                        intent=res.get("intent") or "scene", source="scenes")
    if res.get("intent"):       # observe / dry run: it would have been a scene, nothing was switched
        return Decision("action", res.get("reason") or "looks like a scene command (not executed)", intent=res["intent"],
                        source="scenes", handled=False)
    return None


async def stage_presence(router, text, norm):
    """Who is home, who is where: "who is home", "is Alex home", "who is in the kitchen", "tell Sam dinner is ready when she
    gets home", "we have guests". Asks the Presence app; no answer = not about the household's whereabouts, and the sentence
    carries on."""
    if not router.presence_url or router.session is None or len(norm.split()) > 30:
        return None
    try:
        async with router.session.post(f"{router.presence_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=3)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Presence not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("action", res.get("reason") or "presence question", answer=res["answer"],
                        intent=res.get("intent") or "presence", source="presence")
    if res.get("intent"):       # observe / dry run: it would have been a message or a guest-mode change, nothing was saved
        return Decision("action", res.get("reason") or "looks like a presence command (not executed)", intent=res["intent"],
                        source="presence", handled=False)
    return None


async def stage_briefing(router, text, norm):
    """The daily briefing: "give me the briefing", "what's my day like", "show the briefing on the TV". Asks the Briefing app;
    no answer = not a briefing request, and the sentence carries on."""
    if not router.briefing_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.briefing_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Briefing not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("action", res.get("reason") or "daily briefing", answer=res["answer"],
                        intent=res.get("intent") or "briefing", source="briefing")
    if res.get("intent"):       # observe / dry run: it would have been a briefing, nothing was read or shown
        return Decision("action", res.get("reason") or "looks like a briefing request (not executed)", intent=res["intent"],
                        source="briefing", handled=False)
    return None


async def stage_trivia(router, text, norm):
    """The quiz: "play University Challenge", and then every sentence until the game ends (answers, "pass", "repeat",
    "stop", "that one was wrong"). Asks the Trivia app; no answer = no quiz is running and it is not a quiz request, so the
    sentence carries on. While a game runs the microphone stays open for the next answer (`ask`)."""
    if not router.trivia_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.trivia_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Trivia not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "quiz in progress", question=res["answer"],
                            intent=res.get("intent") or "quiz", source="trivia")
        return Decision("data", res.get("reason") or "quiz", answer=res["answer"],
                        intent=res.get("intent") or "quiz", source="trivia")
    if res.get("intent"):       # observe / dry run: it would have been the quiz, nothing was started
        return Decision("data", res.get("reason") or "looks like a quiz request (not started)", intent=res["intent"],
                        source="trivia", handled=False)
    return None


async def stage_colourdle(router, text, norm):
    """The colour game: "play Colourdle", and then, while it runs, every colour name you say is a guess ("rouge"), plus
    "hint", "my guesses", "give up". Asks the Colourdle app; no answer = no game is running or the sentence is not a colour
    name or a game phrase, and it carries on. Replies keep the microphone open (`ask`) unless the game is over."""
    if not router.colourdle_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.colourdle_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Colourdle not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "colour game", question=res["answer"],
                            intent=res.get("intent") or "colourdle", source="colourdle")
        return Decision("data", res.get("reason") or "colour game", answer=res["answer"],
                        intent=res.get("intent") or "colourdle", source="colourdle")
    if res.get("intent"):       # observe / dry run: it would have been the game, nothing was started
        return Decision("data", res.get("reason") or "looks like a colour game request (not started)", intent=res["intent"],
                        source="colourdle", handled=False)
    return None


async def stage_connections(router, text, norm):
    """The word groups game: "play Connections", and then, while it runs, every colour name you say is a guess ("rouge"), plus
    "hint", "my guesses", "give up". Asks the Connections app; no answer = no game is running or the sentence is not a colour
    name or a game phrase, and it carries on. Replies keep the microphone open (`ask`) unless the game is over."""
    if not router.connections_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.connections_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Connections not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "word groups game", question=res["answer"],
                            intent=res.get("intent") or "connections", source="connections")
        return Decision("data", res.get("reason") or "word groups game", answer=res["answer"],
                        intent=res.get("intent") or "connections", source="connections")
    if res.get("intent"):       # observe / dry run: it would have been the game, nothing was started
        return Decision("data", res.get("reason") or "looks like a word groups game request (not started)", intent=res["intent"],
                        source="connections", handled=False)
    return None


async def stage_pasparet(router, text, norm):
    """The geography game: "play På spåret", and then, while it runs, every place you say is a guess ("Vienna"), plus
    "next clue", "pass", "repeat", "give up". Asks the På spåret app; no answer = no round is running or the sentence is not a
    place or a game phrase, and it carries on. Replies keep the microphone open (`ask`) unless the round is over."""
    if not router.pasparet_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.pasparet_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("På spåret not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "geography game", question=res["answer"],
                            intent=res.get("intent") or "pasparet", source="pasparet")
        return Decision("data", res.get("reason") or "geography game", answer=res["answer"],
                        intent=res.get("intent") or "pasparet", source="pasparet")
    if res.get("intent"):       # observe / dry run: it would have been the game, nothing was started
        return Decision("data", res.get("reason") or "looks like a geography game request (not started)", intent=res["intent"],
                        source="pasparet", handled=False)
    return None


async def stage_lessons(router, text, norm):
    """Paper lessons: "summarise the latest paper", "what papers do I have", "quiz me on the paper", and then, while that
    quiz runs, every sentence is an answer ("B", "they clogged", "skip", "stop the quiz"). Asks the Lessons app; no answer = not
    about a paper and no paper quiz is running, and the sentence carries on. Summaries and quiz questions keep the microphone
    open (`ask`)."""
    if not router.lessons_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.lessons_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Lessons not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "paper lesson", question=res["answer"],
                            intent=res.get("intent") or "lessons", source="lessons")
        return Decision("data", res.get("reason") or "paper lesson", answer=res["answer"],
                        intent=res.get("intent") or "lessons", source="lessons")
    if res.get("intent"):       # observe / dry run: it would have been a lesson or a quiz answer, nothing was started or marked
        return Decision("data", res.get("reason") or "looks like a paper lesson request (not started)", intent=res["intent"],
                        source="lessons", handled=False)
    return None


async def stage_reading(router, text, norm):
    """Reading lists: "make a reading list on solid state batteries", "tell me about number 2", "make a lesson from number 2",
    and the yes/next that answer her own questions. Asks the Reading app; no answer = not about a reading list. The app answers
    within a few seconds even when the search is slower (it says it is on it and announces later), so the wait here is longer than
    for the other stages. Lists read aloud and offers keep the microphone open (`ask`)."""
    if not router.reading_url or router.session is None:
        return None
    try:
        async with router.session.post(f"{router.reading_url}/say", json={"text": text, "execute": router.execute},
                                       timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status != 200:
                return None
            res = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.info("Reading not reachable: %s", e)
        return None
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        if res.get("ask"):
            return Decision("ask", res.get("reason") or "reading list", question=res["answer"],
                            intent=res.get("intent") or "reading", source="reading")
        return Decision("data", res.get("reason") or "reading list", answer=res["answer"],
                        intent=res.get("intent") or "reading", source="reading")
    if res.get("intent"):       # observe / dry run: it would have been a reading list request, nothing was searched or sent
        return Decision("data", res.get("reason") or "looks like a reading list request (not started)", intent=res["intent"],
                        source="reading", handled=False)
    return None


async def stage_action(router, text, norm):
    """The hub's local agent first. It acts only if it understands; otherwise Home Assistant says no_intent_match."""
    if not router.execute:
        if COMMAND_WORDS.match(norm):
            return Decision("action", "starts like a command (not executed)", intent="command-like", handled=False)
        return None
    if router.hub is None:
        return None
    try:
        res = await router.hub.command("conversation/process", text=text, agent_id=LOCAL_AGENT,
                                       language=router.language)
    except Exception as e:
        log.warning("Local agent call failed: %s", e)
        return None
    response = ((res or {}).get("response") or {})
    rtype = response.get("response_type")
    speech = (((response.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
    if rtype == "action_done":
        what = speech or "done"
        done = names((response.get("data") or {}).get("success"))
        return Decision("action", "the hub's local agent understood and did it", answer=what, intent="local-agent",
                        source=done)
    if rtype == "query_answer":
        return Decision("data", "the hub's local agent answered a question about the house", answer=speech,
                        intent="local-state", source="home assistant")
    return None   # error / no_intent_match: not a local command


def names(items):
    return ", ".join(str(i.get("name") or i.get("id")) for i in items or [] if isinstance(i, dict))


async def stage_data(router, text, norm):
    for source in router.data_sources:
        try:
            found = await source(router, text, norm)
        except Exception as e:
            log.warning("Data source %s failed: %s", getattr(source, "__name__", source), e)
            continue
        if found:
            return found
    return None


async def source_clock(router, text, norm):
    now = router.now()
    if CLOCK.match(norm):
        return Decision("data", "the clock", answer=f"It's {now:%H:%M}.", intent="clock", source="clock")
    if DATE.match(norm):
        return Decision("data", "the calendar", answer=f"It's {now:%A}, {now.day} {now:%B}.", intent="date",
                        source="clock")
    return None


async def source_journal(router, text, norm):
    if not RECENT.match(norm):
        return None
    recent = await router.journal_lines()
    if not recent:
        return Decision("data", "the journal is empty", answer="I haven't done anything I can see yet.",
                        intent="journal", source="journal")
    parts = [line.split(" | ")[2] for line in recent[-3:] if line.count(" | ") >= 3]
    return Decision("data", "the action journal", answer="Most recently: " + "; then ".join(parts) + ".",
                    intent="journal", source="journal")


async def source_cache(router, text, norm):
    """An answer the Cache app remembers. No Cache app, no answer or any trouble = not known, the next stage tries."""
    if not router.cache_url or router.session is None:
        return None
    res = await router.cache_call("lookup", {"text": text, "execute": router.execute})
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("data", res.get("reason") or "remembered answer", answer=res["answer"],
                        intent=res.get("intent") or "cache-hit", source="answer cache")
    if res.get("would_answer"):        # observe / dry run: it would have been answered from memory
        return Decision("data", res.get("reason") or "remembered answer (not served)", intent=res.get("intent") or "cache-hit",
                        source="answer cache", handled=False)
    return None


SURE_HINT = re.compile(r"\b(sure|confident|certain|how do you know|your sources?|where did you (get|hear|read|find)|who says)\b")


async def stage_sure(router, text, norm):
    """"How sure are you?" -> the Validator says how sure she was about her last checked answer. No Validator, nothing
    checked lately or any other sentence = not this stage's, the next stage tries."""
    if not router.validator_url or router.session is None or not (0 < len(norm.split()) <= 8 and SURE_HINT.search(norm)):
        return None
    res = await router.validator_call("say", {"text": text, "execute": router.execute}, timeout=3)
    if not isinstance(res, dict):
        return None
    if res.get("handled") and res.get("answer"):
        return Decision("data", res.get("reason") or "how sure she was", answer=res["answer"], intent="how-sure",
                        source="validator", confidence=res.get("confidence"))
    if res.get("would_answer"):        # observe / dry run
        return Decision("data", res.get("reason") or "asks how sure she was (not answered)", intent="how-sure",
                        source="validator", handled=False)
    return None


async def stage_search(router, text, norm):
    if not FACT_SHAPE.match(norm) or NOT_FOR_SEARCH.search(norm):
        return None
    if not router.execute:
        return Decision("search", "looks like a plain factual question (not executed)", intent="fact-question",
                        handled=False)
    if not router.search_url:
        return None
    found, data = await router.search_full(norm)
    if not found:
        return None
    answer, source = found
    check = await router.validate(text, answer, source, search=data)
    if check and check.get("action") == "pass":
        return Decision("claude", f"search found an answer but the sources do not back it up well enough to say it "
                                  f"({check.get('confidence')}%: {check.get('reason')})", intent="doubted-fact",
                        source=source, handled=False, confidence=check.get("confidence"))
    if not check or check.get("remember", True):
        await router.remember(text, answer, f"search: {source}")      # the plain answer, without any warning
    reason = "a plain factual question with a clear answer from search"
    if check:
        reason += f"; checked: {check.get('verdict')} ({check.get('confidence')}%: {check.get('reason')})"
    return Decision("search", reason, answer=(check or {}).get("answer") or answer, intent="fact-question",
                    source=source, confidence=(check or {}).get("confidence"))


async def stage_claude(router, text, norm):
    return Decision("claude", "no local stage could answer it", intent="open", handled=False)


def significant(norm):
    stop = {"the", "a", "an", "is", "are", "was", "were", "of", "in", "on", "to", "what", "who", "when", "where", "how",
            "does", "did", "mean", "tell", "me", "about", "s", "much", "many", "old", "tall", "far", "long", "big"}
    return [w for w in re.findall(r"[a-z0-9]+", norm) if w not in stop and len(w) > 2]


def first_sentences(text, limit=230):
    text = " ".join((text or "").split())
    out = ""
    for part in re.split(r"(?<=[.!?])\s+", text):
        if out and len(out) + len(part) + 1 > limit:
            break
        out = (out + " " + part).strip()
        if len(out) >= 80:
            break
    return out if len(out) <= limit else out[:limit - 1].rsplit(" ", 1)[0] + "…"


def pick_answer(norm, data):
    """The best short answer in a SearXNG result, or None when nothing is clearly about the question."""
    words = significant(norm)
    for a in data.get("answers") or []:
        text = a.get("answer") if isinstance(a, dict) else a
        if text:
            return first_sentences(str(text)), "search answer"
    for box in data.get("infoboxes") or []:
        text, title = box.get("content") or "", box.get("infobox") or ""
        if len(text) >= 40 and (not words or any(w in (title + " " + text).lower() for w in words)):
            return first_sentences(text), title or "infobox"
    for r in (data.get("results") or [])[:3]:
        text, title = r.get("content") or "", r.get("title") or ""
        if len(text) >= 60 and words and sum(w in (title + " " + text).lower() for w in words) >= (len(words) + 1) // 2:
            host = re.sub(r"^https?://(www\.)?", "", r.get("url") or "").split("/")[0]
            return first_sentences(text), host or title
    return None


# ---------------------------------------------------------------------------------------------------
# Short answer first, then "Want to hear more?"
# ---------------------------------------------------------------------------------------------------
MORE_OFFER = "Want to hear more?"
MORE_SECONDS = 120
NEVER_CUT = {"clock", "date", "thumbs", "inbox", "notes", "timers", "reminders", "more", "how-sure", "lessons-list", "lessons-terms", "lessons-takeaways", "lessons-quiz-end", "reading-made", "reading-read", "reading-detail", "reading-lists", "reading-lesson"}     # short by nature, or asked for in full
ABBREVIATIONS = {"mr", "mrs", "ms", "dr", "prof", "st", "vs", "etc", "e.g", "i.e", "no", "jr", "sr", "inc", "ltd", "approx"}
YES_MORE = {"yes", "yeah", "yep", "yup", "sure", "more", "go on", "go ahead", "carry on", "continue", "tell me more",
            "yes tell me more", "yes more", "yes go on", "yes go ahead", "ok go on", "okay go on", "ok", "okay",
            "i do", "i would", "do", "please do", "more details", "give me more", "go on then", "yes do"}
NO_MORE = {"no", "nope", "no no", "no thanks", "not now", "that's enough", "that is enough", "enough", "never mind",
           "nevermind", "i'm good", "that's all", "that will do", "that's fine", "i'm fine", "that's okay", "no more"}


def split_sentences(text):
    """Sentences of a spoken answer; a new line is also a break. 'Dr. Who' and 'U.S. Army' stay together."""
    out = []
    for line in str(text or "").splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        glue = False
        for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", line):
            if glue and out:
                out[-1] += " " + piece
            else:
                out.append(piece)
            last = piece.split()[-1]
            word = last[:-1].lower() if last.endswith(".") else ""
            glue = bool(word) and (word in ABBREVIATIONS or (len(word) == 1 and word.isalpha()) or "." in word)
    return out


def shorten(answer, limit=160):
    """(first, rest) when the answer is long: its first sentence and everything after it. None when it can stay whole."""
    flat = " ".join(str(answer or "").split())
    if not limit or len(flat) <= limit:
        return None
    parts = split_sentences(answer)
    if not parts:
        return None
    first, rest = parts[0], parts[1:]
    if len(first) > max(limit, 200):     # one long sentence: cut it at a comma, a semicolon or a dash if there is one
        cut = max((first.rfind(m, 50, 200) for m in (", ", "; ", " - ", " — ")), default=-1)
        if cut < 0:
            return None
        head, tail = first[:cut].rstrip(" ,;-—"), first[cut:].lstrip(" ,;-—")
        first, rest = head + ".", ([tail[:1].upper() + tail[1:]] if tail else []) + rest
    if not rest:
        return None
    return first, " ".join(rest)


async def stage_more(router, text, norm):
    """"Want to hear more?" -> "yes": speaks the rest of the last cut answer. Anything else drops it."""
    pending = router.pending
    if not pending or not router.execute:
        return None
    router.pending = None
    if router.clock() - pending["at"] > MORE_SECONDS:
        return None
    if norm in YES_MORE:
        return Decision("data", "she offered more and was told yes", answer=pending["rest"], intent="more",
                        source="short answer")
    if norm in NO_MORE:
        return Decision("data", "she offered more and was told no", answer="Okay.", intent="more", source="short answer")
    return None


class Router:
    def __init__(self, hub=None, session=None, execute=True, search_url="", language="en", journal=None, now=None,
                 clock=time.time, inbox_url="", cache_url="", learn=True, feedback_url="", notes_url="", timers_url="",
                 short_chars=0, scenes_url="", trivia_url="", colourdle_url="", connections_url="", pasparet_url="", briefing_url="",
                 validator_url="", lessons_url="", reminders_url="", reading_url="", presence_url=""):
        self.hub, self.session, self.execute = hub, session, execute
        self.short_chars = short_chars      # 0: spoken answers are never cut
        self.pending = None                 # {"rest", "at"}: what was left out of her last cut answer
        self.search_url, self.language = search_url.rstrip("/"), language
        self.inbox_url = (inbox_url or "").rstrip("/")
        self.cache_url, self.learn = (cache_url or "").rstrip("/"), learn
        self.feedback_url = (feedback_url or "").rstrip("/")
        self.notes_url = (notes_url or "").rstrip("/")
        self.timers_url = (timers_url or "").rstrip("/")
        self.scenes_url = (scenes_url or "").rstrip("/")
        self.trivia_url = (trivia_url or "").rstrip("/")
        self.colourdle_url = (colourdle_url or "").rstrip("/")
        self.connections_url = (connections_url or "").rstrip("/")
        self.pasparet_url = (pasparet_url or "").rstrip("/")
        self.briefing_url = (briefing_url or "").rstrip("/")
        self.presence_url = (presence_url or "").rstrip("/")
        self.validator_url = (validator_url or "").rstrip("/")
        self.lessons_url = (lessons_url or "").rstrip("/")
        self.reminders_url = (reminders_url or "").rstrip("/")
        self.reading_url = (reading_url or "").rstrip("/")
        self.background = set()
        self.journal_reader = journal      # async () -> list of lines, or None
        self.now = now or datetime.now
        self.clock = clock
        self.data_sources = [source_clock, source_journal]
        if self.cache_url:
            self.data_sources.append(source_cache)       # last data source: the cheap exact ones go first
        self.stages = [("ask", stage_ask), ("action", stage_action), ("data", stage_data), ("search", stage_search),
                       ("claude", stage_claude)]
        if self.inbox_url:
            self.add_stage("inbox", stage_inbox, after="ask")      # job inbox: before the hub's agent can misread it
        if self.notes_url:
            self.add_stage("notes", stage_notes, after="inbox" if self.inbox_url else "ask")   # before the hub's agent too
        if self.timers_url:     # right after notes (or inbox, or ask): before the hub's agent, which has unnamed timers only
            prev = "notes" if self.notes_url else "inbox" if self.inbox_url else "ask"
            self.add_stage("timers", stage_timers, after=prev)
        if self.scenes_url:     # right after timers (or notes, inbox, ask): before the hub's agent, so the scenes file is the truth
            prev = "timers" if self.timers_url else "notes" if self.notes_url else "inbox" if self.inbox_url else "ask"
            self.add_stage("scenes", stage_scenes, after=prev)
        if self.briefing_url:   # right after scenes (or the stage before it): "give me the briefing" is not for the hub's agent or search
            prev = ("scenes" if self.scenes_url else "timers" if self.timers_url else "notes" if self.notes_url
                    else "inbox" if self.inbox_url else "ask")
            self.add_stage("briefing", stage_briefing, after=prev)
        if self.presence_url:   # right after the household stages: before the hub's agent
            prev = ("briefing" if self.briefing_url else "scenes" if self.scenes_url else "timers" if self.timers_url
                    else "notes" if self.notes_url else "inbox" if self.inbox_url else "ask")
            self.add_stage("presence", stage_presence, after=prev)
        if self.validator_url:
            self.add_stage("sure", stage_sure, after="ask")     # "how sure are you?"
        if self.feedback_url:
            self.add_stage("feedback", stage_feedback, before="ask")   # thumbs: first, "wrong" is not a question
        if self.short_chars:
            self.add_stage("more", stage_more, before=self.stages[0][0])   # "yes" to "Want to hear more?": before all
        if self.connections_url:
            self.add_stage("connections", stage_connections, before=self.stages[0][0])   # a running word groups game: after the others
        if self.pasparet_url:
            self.add_stage("pasparet", stage_pasparet, before=self.stages[0][0])   # a running geography round: after the other games
        if self.colourdle_url:
            self.add_stage("colourdle", stage_colourdle, before=self.stages[0][0])   # a running colour game: right after the quiz
        if self.trivia_url:
            self.add_stage("trivia", stage_trivia, before=self.stages[0][0])   # a running quiz takes every sentence: first of all
        if self.lessons_url:    # before the quiz app: "quiz me on the paper" is ours, "quiz me" is theirs
            self.add_stage("lessons", stage_lessons, before=self.stages[0][0])
        if self.reading_url:    # first of all: its yes/next answer its own questions; its phrases name a reading list or a numbered paper
            self.add_stage("reading", stage_reading, before=self.stages[0][0])
        if self.reminders_url:
            self.add_stage("reminders", stage_reminders, before=self.stages[0][0])   # "done" / "not yet" to a reminder she just asked about

    def add_stage(self, name, fn, before=None, after=None):
        names_ = [n for n, _ in self.stages]
        ref = before or after
        i = names_.index(ref) if ref in names_ else len(self.stages) - 1   # default: just before the Claude fallback
        self.stages.insert(i + (1 if after else 0), (name, fn))

    def add_data_source(self, fn):
        self.data_sources.append(fn)

    async def cache_call(self, what, payload):
        """POST to the Cache app. Returns its JSON answer, or None when it is not there (never raises)."""
        try:
            async with self.session.post(f"{self.cache_url}/{what}", json=payload,
                                         timeout=aiohttp.ClientTimeout(total=2)) as r:
                if r.status != 200:
                    return None
                return await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.info("Cache not reachable: %s", e)
            return None

    async def feedback_call(self, what, payload):
        """POST to the Feedback app. Returns its JSON answer, or None when it is not there (never raises)."""
        try:
            async with self.session.post(f"{self.feedback_url}/{what}", json=payload,
                                         timeout=aiohttp.ClientTimeout(total=2)) as r:
                if r.status != 200:
                    return None
                return await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.info("Feedback not reachable: %s", e)
            return None

    def spawn(self, coro):
        """Run something in the background without holding up the spoken answer."""
        task = asyncio.ensure_future(coro)
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    async def note_turn(self, text, answer, decision=None, stage="", source=""):
        """Tell the Feedback app what she just answered, so "good" / "wrong" know what they are about."""
        if not (self.feedback_url and self.session is not None and text and answer):
            return None
        d = decision
        return await self.feedback_call("turn", {
            "text": text, "answer": answer, "stage": (d.stage if d else stage), "intent": d.intent if d else "",
            "source": (d.source if d and d.source else source), "reason": d.reason if d else "",
            "ms": d.ms if d else 0})

    async def remember(self, text, answer, source):
        """Hand an answer to the Cache app; it decides whether the question and answer may be remembered."""
        if not (self.cache_url and self.learn and self.session is not None and text and answer):
            return None
        res = await self.cache_call("store", {"text": text, "answer": answer, "source": source})
        if isinstance(res, dict) and not res.get("stored"):
            log.debug("Cache did not keep it: %s", res.get("reason"))
        return res

    async def journal_lines(self):
        return await self.journal_reader() if self.journal_reader else []

    async def search_full(self, norm):
        """(the best short answer or None, the whole SearXNG answer or None). The Validator compares the rest of it."""
        try:
            async with self.session.get(f"{self.search_url}/search", params={"q": norm, "format": "json"},
                                        timeout=aiohttp.ClientTimeout(total=6)) as r:
                if r.status != 200:
                    return None, None
                data = await r.json(content_type=None)
                return pick_answer(norm, data), data
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.info("Search failed: %s", e)
            return None, None

    async def search(self, norm):
        return (await self.search_full(norm))[0]

    async def validator_call(self, what, payload, timeout=10):
        """POST to the Validator app. Returns its JSON answer, or None when it is not there (never raises)."""
        try:
            async with self.session.post(f"{self.validator_url}/{what}", json=payload,
                                         timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                if r.status != 200:
                    return None
                return await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            log.info("Validator not reachable: %s", e)
            return None

    async def validate(self, text, answer, source, search=None):
        """The Validator's verdict on an answer, or None (no Validator, or any trouble: then the answer is used as before).
        `search` is the SearXNG answer the answer came from; without it the Validator asks SearXNG itself."""
        if not (self.validator_url and self.session is not None and text and answer):
            return None
        payload = {"text": text, "answer": answer, "source": source, "gather": True}
        if isinstance(search, dict):
            payload["search"] = {
                "answers": (search.get("answers") or [])[:5],
                "infoboxes": [{k: b.get(k) for k in ("id", "infobox", "content", "urls")}
                              for b in (search.get("infoboxes") or [])[:3] if isinstance(b, dict)],
                "results": [{k: r.get(k) for k in ("url", "title", "content")}
                            for r in (search.get("results") or [])[:12] if isinstance(r, dict)]}
        res = await self.validator_call("validate", payload)
        return res if isinstance(res, dict) and res.get("verdict") else None

    async def remember_checked(self, text, answer, source):
        """Like remember(), but a Claude answer is first checked by the Validator; one the sources contradict is not kept."""
        check = await self.validate(text, answer, source)
        if check and not check.get("remember", True):
            log.info("Not remembered, the Validator doubts it (%s%%: %s)", check.get("confidence"), check.get("reason"))
            return {"stored": False, "reason": f"the validator doubts it ({check.get('confidence')}%: {check.get('reason')})"}
        return await self.remember(text, answer, source)

    def brief(self, decision_or_answer, intent="", stage=""):
        """The spoken answer, cut after its first sentence when it is long. Returns (spoken, cut). Remembers the rest."""
        answer = decision_or_answer
        if not self.short_chars or not self.execute or stage not in ("data", "search", "claude") or intent in NEVER_CUT:
            return answer, False
        parts = shorten(answer, self.short_chars)
        if not parts:
            return answer, False
        first, rest = parts
        self.pending = {"rest": rest, "at": self.clock()}
        return f"{first} {MORE_OFFER}", True

    async def route(self, text):
        started = self.clock()
        norm = normalize(text)
        decision = None
        for name, fn in self.stages:
            decision = await fn(self, text, norm)
            if decision:
                break
        decision = decision or Decision("claude", "no stage matched", handled=False)
        if decision.handled and decision.answer:
            decision.answer, decision.offer_more = self.brief(decision.answer, decision.intent, decision.stage)
        decision.ms = int((self.clock() - started) * 1000)
        decision.text = text
        return decision


# ---------------------------------------------------------------------------------------------------
# Hub plumbing (same websocket class as Journal and Phrasebook)
# ---------------------------------------------------------------------------------------------------
class Hub:
    """One websocket to Home Assistant: commands and subscriptions."""

    def __init__(self, session, token, ws_url):
        self.session, self.token, self.ws_url = session, token, ws_url
        self.ws = None
        self.msg_id = 0
        self.pending = {}
        self.handlers = {}
        self.reader = None

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30)
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_required":
            raise ConnectionError("unexpected greeting")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")
        self.pending, self.handlers = {}, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                for item in data if isinstance(data, list) else [data]:
                    mid = item.get("id")
                    if item.get("type") == "result" and mid in self.pending:
                        self.pending.pop(mid).set_result(item)
                    elif item.get("type") == "event" and mid in self.handlers:
                        asyncio.create_task(self._handle(self.handlers[mid], item.get("event") or {}))
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed"))
            self.pending = {}

    @staticmethod
    async def _handle(handler, event):
        try:
            await handler(event)
        except Exception as e:
            log.warning("Event handling failed: %s", e)

    async def command(self, ctype, handler=None, **fields):
        if self.ws is None or self.ws.closed:
            raise ConnectionError("not connected to Home Assistant")
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        if handler:
            self.handlers[mid] = handler
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, 30)
        if not res.get("success"):
            self.handlers.pop(mid, None)
            raise RuntimeError(f"{ctype}: {(res.get('error') or {}).get('message')}")
        return res.get("result")

    async def wait_closed(self):
        if self.reader:
            await self.reader

    async def close(self):
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()


# ---------------------------------------------------------------------------------------------------
# Records: decisions.jsonl, the journal event, counts
# ---------------------------------------------------------------------------------------------------
def clip(text, limit=160):
    text = " ".join(str(text).replace("|", "/").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


PRIVATE_PHRASES = "note that,take a note,make a note,remember that,remember this,i put"


def is_private(text, phrases):
    """True if the text holds one of the phrases as whole words. Such a sentence is never written anywhere."""
    return any(re.search(rf"\b{re.escape(p)}\b", text, re.IGNORECASE) for p in phrases)


class Recorder:
    def __init__(self, path, hub=None, journal="all", keep_lines=20000, log_text=True, private=PRIVATE_PHRASES):
        self.private = [p.strip() for p in private.split(",") if p.strip()]
        self.path, self.hub, self.journal, self.keep_lines, self.log_text = Path(path), hub, journal, keep_lines, log_text
        self.counts = {}
        self.lines = 0

    async def record(self, decision, by, would_have=None, journal=True):
        if is_private(f"{decision.text} {decision.answer} {decision.question}", self.private):
            return
        row = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "by": by,
               "stage": decision.stage, "intent": decision.intent, "reason": decision.reason, "ms": decision.ms}
        if self.log_text:
            row["text"] = decision.text
        if would_have:
            row["would_have"] = would_have
        if decision.confidence is not None:
            row["confidence"] = decision.confidence
        key = would_have or decision.stage
        self.counts[key] = self.counts.get(key, 0) + 1
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.lines += 1
            if self.lines > self.keep_lines * 1.1:
                self.trim()
        except OSError as e:
            log.warning("Could not write %s: %s", self.path, e)
        if journal and self.journal != "off" and self.hub is not None:
            await self.tell_journal(decision, would_have)

    def trim(self):
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)[-self.keep_lines:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(lines), encoding="utf-8")
            tmp.replace(self.path)
            self.lines = len(lines)
        except OSError as e:
            log.warning("Could not trim %s: %s", self.path, e)

    async def tell_journal(self, d, would_have):
        if self.journal == "actions" and d.stage != "action":
            return
        if would_have:
            what = f"Router: went to Claude; {would_have} could have answered ({d.intent})"
        else:
            say = d.answer or d.question
            what = f"Router: {d.stage}" + (f" -> {clip(say, 100)}" if say else " -> passed on")
        try:
            await self.hub.command("fire_event", event_type=EVENT, event_data={
                "by": "router", "what": what, "why": f'heard "{clip(d.text, 100)}"; {d.reason}'})
        except Exception as e:
            log.warning("Could not tell the journal: %s", e)

    async def tell_brief(self, text):
        """One journal line for an answer that was cut short, so a missing second half is never a mystery."""
        if self.journal == "off" or self.hub is None:
            return
        try:
            await self.hub.command("fire_event", event_type=EVENT, event_data={
                "by": "router", "what": "Router: gave the short answer first and offered more",
                "why": f'heard "{clip(text, 100)}"; the full answer was too long to say in one go'})
        except Exception as e:
            log.warning("Could not tell the journal: %s", e)

    def stats(self):
        total = sum(self.counts.values())
        return {"total": total, "by_stage": dict(self.counts)}


# ---------------------------------------------------------------------------------------------------
# Observe: finished Assist runs -> which stage each sentence took
# ---------------------------------------------------------------------------------------------------
def run_summary(events):
    """(words, went_local, response_type, speech, time) of one finished Assist run, or None if not finished."""
    words, at, end = "", None, None
    for e in events:
        data, typ = e.get("data") or {}, e.get("type")
        if typ == "run-start":
            at = parse_ts(e.get("timestamp"))
        elif typ == "stt-end":
            words = ((data.get("stt_output") or {}).get("text") or words).strip()
        elif typ == "intent-start":
            words = words or str(data.get("intent_input") or "").strip()
        elif typ == "intent-end":
            end = (data, parse_ts(e.get("timestamp")))
    if not end or not words:
        return None
    response = (end[0].get("intent_output") or {}).get("response") or {}
    speech = (((response.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
    return words, bool(end[0].get("processed_locally")), response.get("response_type"), speech, end[1] or at


class Observer:
    def __init__(self, hub, router, recorder, poll=5.0, now=None, satellites=()):
        self.hub, self.router, self.rec, self.poll, self.satellites = hub, router, recorder, poll, list(satellites)
        self.started_at = time.time() if now is None else now
        self.seen = set()
        self.reading = asyncio.Lock()

    def fresh(self, ts):
        return ts is None or ts >= self.started_at - 60

    async def classify(self, words, local, rtype, speech):
        """A run's real stage, and for runs that went to Claude, the stage the rules say could have taken it."""
        if local and rtype == "action_done":
            return Decision("action", "the hub's local agent did it", answer=speech, intent="local-agent", text=words), None
        if local and rtype == "query_answer":
            return Decision("data", "the hub's local agent answered", answer=speech, intent="local-state", text=words), None
        dry = await self.router.route(words)   # router.execute is False in observe mode
        real = Decision("claude", "the hub could not handle it; Claude answered", intent=dry.intent or "open",
                        text=words, handled=True)
        could = dry.stage if dry.stage in ("data", "search", "ask", "action") else None
        if dry.stage == "action" and not local:
            could = "action"   # command-like wording the hub did not understand: a new local rule is wanted
        return real, could

    async def rate(self, words, speech, real):
        """Thumbs for the Feedback app: a rating is saved (True: nothing more to do with it), any other answer is
        handed over as the one the next thumb is about."""
        r = self.router
        if not r.feedback_url:
            return False
        if maybe_thumbs(normalize(words)):
            res = await r.feedback_call("say", {"text": words, "execute": True})
            if isinstance(res, dict) and res.get("handled"):
                return True
        if speech:
            await r.note_turn(words, speech, real)
        return False

    async def learn(self, words, local, rtype, speech):
        """Claude's answers to plain questions go to the Cache; "that was wrong" tells it to drop the last one."""
        r = self.router
        if not (r.cache_url and r.learn) or local or not speech:
            return
        if FORGET.match(normalize(words)):
            await r.cache_call("lookup", {"text": words, "execute": True})
        elif rtype in ("query_answer", "action_done"):
            if r.validator_url:
                r.spawn(r.remember_checked(words, speech, "Claude"))
            else:
                await r.remember(words, speech, "Claude")

    async def read_runs(self):
        async with self.reading:
            listing = await self.hub.command("assist_pipeline/pipeline/list")
            for pipe in listing.get("pipelines", []):
                runs = await self.hub.command("assist_pipeline/pipeline_debug/list", pipeline_id=pipe["id"])
                for run in runs.get("pipeline_runs", []):
                    rid = run.get("pipeline_run_id")
                    if not rid or rid in self.seen or not self.fresh(parse_ts(run.get("timestamp"))):
                        continue
                    detail = await self.hub.command("assist_pipeline/pipeline_debug/get", pipeline_id=pipe["id"],
                                                    pipeline_run_id=rid)
                    events = detail.get("events", [])
                    if not any(e.get("type") in ("intent-end", "run-end", "error") for e in events):
                        continue
                    self.seen.add(rid)
                    summary = run_summary(events)
                    if not summary or not self.fresh(summary[4]):
                        continue
                    words, local, rtype, speech, _ = summary
                    real, could = await self.classify(words, local, rtype, speech)
                    if not await self.rate(words, speech, real):
                        await self.learn(words, local, rtype, speech)
                    # Journal already writes the local actions itself; only the rest is news for it.
                    await self.rec.record(real, "observe", would_have=could, journal=(real.stage != "action"))
            if len(self.seen) > 5000:
                self.seen = set(list(self.seen)[-1000:])

    async def on_satellite(self, event):
        await asyncio.sleep(0.3)
        await self.read_runs()

    async def session(self):
        await self.hub.connect()
        if self.satellites:
            await self.hub.command("subscribe_trigger", handler=self.on_satellite,
                                   trigger={"platform": "state", "entity_id": self.satellites})
        log.info("Observing Assist runs; decisions go to %s", self.rec.path)
        poller = asyncio.create_task(self._poller())
        try:
            await self.hub.wait_closed()
        finally:
            poller.cancel()

    async def _poller(self):
        while True:
            try:
                await self.read_runs()
            except Exception as e:
                log.debug("Could not read the Assist runs: %s", e)
            await asyncio.sleep(self.poll)


# ---------------------------------------------------------------------------------------------------
# Serve: POST /route
# ---------------------------------------------------------------------------------------------------
def make_app(router, recorder):
    async def route(request):
        try:
            body = await request.json()
            text = str(body["text"])
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text='send JSON like {"text": "what time is it"}')
        execute = body.get("execute", True)
        if execute is False:
            dry = Router(None, router.session, execute=False, search_url=router.search_url, now=router.now,
                         inbox_url=router.inbox_url, cache_url=router.cache_url, learn=False,
                         feedback_url=router.feedback_url, notes_url=router.notes_url, timers_url=router.timers_url,
                         short_chars=router.short_chars, scenes_url=router.scenes_url,
                         trivia_url=router.trivia_url, colourdle_url=router.colourdle_url,
                         connections_url=router.connections_url, pasparet_url=router.pasparet_url,
                         briefing_url=router.briefing_url, validator_url=router.validator_url,
                         lessons_url=router.lessons_url, reminders_url=router.reminders_url, reading_url=router.reading_url,
                         presence_url=router.presence_url)
            dry.stages, dry.data_sources = router.stages, router.data_sources
            decision = await dry.route(text)
        else:
            decision = await router.route(text)
        await recorder.record(decision, "serve", journal=execute is not False)
        if decision.offer_more:
            await recorder.tell_brief(text)
        if execute is not False and router.execute and decision.handled and decision.answer and decision.source != "feedback":
            router.spawn(router.note_turn(text, decision.answer, decision))
        res = decision.public()
        res["serving"] = bool(router.execute) and execute is not False   # False: observe mode, nothing was done
        return web.json_response(res)

    async def learn(request):
        """For whatever carries Claude's answer: POST /learn {"text": "...", "answer": "..."} -> the Cache decides."""
        try:
            body = await request.json()
            text, answer = str(body["text"]), str(body["answer"])
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text='send JSON like {"text": "who wrote hamlet", "answer": "Shakespeare."}')
        router.spawn(router.note_turn(text, answer, stage="claude", source=str(body.get("source") or "Claude")))
        source = str(body.get("source") or "Claude")
        if router.validator_url and router.cache_url and router.learn:
            router.spawn(router.remember_checked(text, answer, source))      # the check takes a few seconds: not waited for
            return web.json_response({"stored": False, "reason": "being checked by the validator first"})
        res = await router.remember(text, answer, source)
        return web.json_response(res or {"stored": False, "reason": "no cache app, or learning is off"})

    async def brief(request):
        """For whatever carries Claude's answer: POST /brief {"text", "answer"} -> {"answer": spoken, "offer_more": bool}.
        A long answer comes back as its first sentence plus "Want to hear more?"; the rest waits for "yes"."""
        try:
            body = await request.json()
            text, answer = str(body.get("text") or ""), str(body["answer"])
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text='send JSON like {"text": "why is the sky blue", "answer": "A long answer."}')
        spoken, cut = router.brief(answer, stage="claude")
        if cut:
            await recorder.tell_brief(text)
        return web.json_response({"answer": spoken, "offer_more": cut, "serving": bool(router.execute)})

    async def stats(request):
        return web.json_response(recorder.stats())

    async def recent(request):
        try:
            n = max(1, min(500, int(request.query.get("n", "50"))))
            lines = recorder.path.read_text(encoding="utf-8").splitlines()[-n:]
        except (ValueError, OSError):
            lines = []
        return web.Response(text="\n".join(lines), content_type="text/plain", charset="utf-8")

    async def index(request):
        s = recorder.stats()
        rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in sorted(s["by_stage"].items()))
        return web.Response(text=f"<h3>Router</h3><p>{s['total']} decisions since the app started.</p>"
                                 f"<table>{rows}</table><p><a href='api/recent'>last decisions</a></p>",
                            content_type="text/html")

    app = web.Application()
    app.add_routes([web.get("/", index), web.post("/route", route), web.post("/api/route", route),
                    web.post("/learn", learn), web.post("/brief", brief), web.get("/api/stats", stats), web.get("/api/recent", recent)])
    return app


def split_list(text):
    return [p.strip() for p in (text or "").split(",") if p.strip()]


async def amain():
    share = Path(os.environ.get("SHARE_ROOT", "/share"))
    folder = (os.environ.get("ROUTER_FOLDER") or "allegra-router").strip().strip("/")
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    mode = os.environ.get("MODE", "observe")
    api = os.environ.get("HA_API", "http://supervisor/core/api").rstrip("/")
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token, os.environ.get("HA_WS", "ws://supervisor/core/websocket"))

        async def journal_reader():
            try:
                async with session.get(f"{api}/states/{JOURNAL_SENSOR}",
                                       headers={"Authorization": f"Bearer {token}"}) as r:
                    if r.status != 200:
                        return []
                    recent = ((await r.json()).get("attributes") or {}).get("recent") or ""
                    return [l for l in recent.splitlines() if l.strip() and l != "nothing yet"]
            except aiohttp.ClientError:
                return []

        serve = mode == "serve"
        router = Router(hub, session, execute=serve, search_url=os.environ.get("SEARCH_URL", ""),
                        inbox_url=os.environ.get("INBOX_URL", ""), cache_url=os.environ.get("CACHE_URL", ""),
                        learn=os.environ.get("LEARN", "true") == "true",
                        feedback_url=os.environ.get("FEEDBACK_URL", ""), notes_url=os.environ.get("NOTES_URL", ""), timers_url=os.environ.get("TIMERS_URL", ""),
                        scenes_url=os.environ.get("SCENES_URL", ""), trivia_url=os.environ.get("TRIVIA_URL", ""),
                        colourdle_url=os.environ.get("COLOURDLE_URL", ""),
                        connections_url=os.environ.get("CONNECTIONS_URL", ""),
                        pasparet_url=os.environ.get("PASPARET_URL", ""),
                        briefing_url=os.environ.get("BRIEFING_URL", ""),
                        validator_url=os.environ.get("VALIDATOR_URL", ""),
                        lessons_url=os.environ.get("LESSONS_URL", ""),
                        reminders_url=os.environ.get("REMINDERS_URL", ""),
                        reading_url=os.environ.get("READING_URL", ""), presence_url=os.environ.get("PRESENCE_URL", ""),
                        short_chars=(int(os.environ.get("SHORT_CHARS") or 160) if os.environ.get("SHORT_ANSWERS", "true") == "true" else 0),
                        language=os.environ.get("LANGUAGE", "en"), journal=journal_reader)
        rec = Recorder(share / folder / "decisions.jsonl", hub, journal=os.environ.get("JOURNAL", "all"),
                       keep_lines=int(os.environ.get("KEEP_LINES") or 20000),
                       log_text=os.environ.get("LOG_TEXT", "true") == "true",
                       private=os.environ.get("PRIVATE_PHRASES", PRIVATE_PHRASES))
        runner = web.AppRunner(make_app(router, rec))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("INGRESS_PORT", "8099"))).start()
        observer = Observer(hub, Router(None, session, execute=False, search_url="", now=router.now,
                                    journal=journal_reader, inbox_url=router.inbox_url,
                                        cache_url=router.cache_url, learn=router.learn,
                                        feedback_url=router.feedback_url, notes_url=router.notes_url,
                                        timers_url=router.timers_url, scenes_url=router.scenes_url,
                                        trivia_url=router.trivia_url, colourdle_url=router.colourdle_url,
                                        connections_url=router.connections_url, pasparet_url=router.pasparet_url,
                                        briefing_url=router.briefing_url, validator_url=router.validator_url,
                                        lessons_url=router.lessons_url, reminders_url=router.reminders_url,
                                        reading_url=router.reading_url, presence_url=router.presence_url), rec,
                            poll=float(os.environ.get("POLL_SECONDS") or 5),
                            satellites=split_list(os.environ.get("SATELLITES")))
        observer.router.stages, observer.router.data_sources = router.stages, router.data_sources
        delay = 5
        while True:
            try:
                if serve:
                    await hub.connect()
                    log.info("Serving /route; decisions go to %s", rec.path)
                    await hub.wait_closed()
                else:
                    await observer.session()
                delay = 5
            except Exception as e:
                log.warning("Connection lost (%s); retrying in %d s", e, delay)
            await hub.close()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())


if __name__ == "__main__":
    main()
