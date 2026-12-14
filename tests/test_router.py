"""Router tests: order of stages, wrong-word questions, local data, search answers, observe mode, journal events,
extension point. Run: python tests/test_router.py"""
import asyncio
import json
import sys
import time
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "router"))
import router as rt  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


def ts(offset=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


class FakeHub:
    """Home Assistant: a local agent that knows 'turn on the kitchen light', plus fire_event and the Assist runs."""

    def __init__(self, runs=None):
        self.sent, self.runs = [], runs or {}

    async def command(self, ctype, handler=None, **f):
        self.sent.append((ctype, f))
        if ctype == "conversation/process":
            if f["text"].lower().startswith("turn on the kitchen light"):
                return {"response": {"response_type": "action_done", "speech": {"plain": {"speech": "Turned on the light"}},
                                     "data": {"success": [{"name": "Kitchen light"}]}}}
            if f["text"].lower() == "is the kitchen light on":
                return {"response": {"response_type": "query_answer", "speech": {"plain": {"speech": "Yes, it is on"}}}}
            return {"response": {"response_type": "error", "data": {"code": "no_intent_match"}}}
        if ctype == "assist_pipeline/pipeline/list":
            return {"pipelines": [{"id": "p"}]}
        if ctype == "assist_pipeline/pipeline_debug/list":
            return {"pipeline_runs": [{"pipeline_run_id": r, "timestamp": ts()} for r in self.runs]}
        if ctype == "assist_pipeline/pipeline_debug/get":
            return {"events": self.runs[f["pipeline_run_id"]]}
        return None

    def events(self):
        return [f["event_data"] for c, f in self.sent if c == "fire_event"]


class FakeSession:
    def __init__(self, payload):
        self.payload = payload

    def get(self, url, params=None, timeout=None):
        payload = self.payload

        class R:
            status = 200

            async def __aenter__(s):
                return s

            async def __aexit__(s, *a):
                return False

            async def json(s, content_type=None):
                return payload
        return R()


def run_events(words, local, rtype, speech=""):
    return [{"type": "run-start", "timestamp": ts()},
            {"type": "stt-end", "data": {"stt_output": {"text": words}}, "timestamp": ts()},
            {"type": "intent-end", "timestamp": ts(), "data": {"processed_locally": local, "intent_output": {
                "response": {"response_type": rtype, "speech": {"plain": {"speech": speech}}}}}}]


WIKI = {"results": [{"title": "Canberra - Wikipedia", "url": "https://en.wikipedia.org/wiki/Canberra",
                     "content": "Canberra is the capital city of Australia. Founded following the federation of the colonies in 1901, it is located in the Australian Capital Territory."}]}


async def main():
    out = Path(tempfile.mkdtemp())
    fixed = datetime(2026, 12, 11, 19, 5)
    hub = FakeHub()
    journal = ["2026-12-11 19:00:00 | local | Turned on the light -> done: Kitchen light | heard \"x\"",
               "2026-12-11 19:01:00 | claude | HassLightSet area=Bedroom -> done: Bedroom | asked \"y\""]

    async def jr():
        return journal

    r = rt.Router(hub, FakeSession(WIKI), execute=True, search_url="http://s", now=lambda: fixed, journal=jr)

    # normalize
    check("normalize strips name and politeness", rt.normalize("Hey Allegra, turn on the light please!") == "turn on the light")

    # 1 action first
    d = await r.route("Turn on the kitchen light")
    check("action: the local agent acts", d.stage == "action" and d.answer == "Turned on the light" and d.source == "Kitchen light")
    d = await r.route("is the kitchen light on")
    check("a house question the hub answers counts as data", d.stage == "data" and d.answer.startswith("Yes"))

    # wrong-word recovery, before anything runs
    n = len(hub.sent)
    d = await r.route("banana")
    check("one odd word -> ask, nothing sent to the hub", d.stage == "ask" and "banana" in d.question and len(hub.sent) == n)
    d = await r.route("turn on the")
    check("cut-off sentence -> ask", d.stage == "ask" and not d.handled is False)
    check("'stop' alone is fine", (await r.route("stop")).stage != "ask")
    check("empty -> ask", (await r.route("  ")).stage == "ask")

    # 2 data
    d = await r.route("What time is it?")
    check("clock", d.stage == "data" and d.answer == "It's 19:05.")
    d = await r.route("what's the date today")
    check("date", d.stage == "data" and "Friday, 11 December" in d.answer)
    d = await r.route("What did you just do?")
    check("journal answer uses the last lines", d.stage == "data" and "HassLightSet" in d.answer and d.intent == "journal")
    journal.clear()
    check("empty journal is said plainly", "haven't done" in (await r.route("what did you just do")).answer)

    # 3 search
    d = await r.route("What is the capital of Australia?")
    check("search answers a plain fact", d.stage == "search" and d.answer.startswith("Canberra is the capital") and d.source == "en.wikipedia.org")
    d = await r.route("Who is the prime minister of the UK")
    check("search with an off-topic result falls to Claude", d.stage == "claude")
    for q in ("what is the capital of my garden", "why is the sky blue", "write a poem about the capital of France",
              "how many lights are on in the house"):
        check(f"not search: {q}", (await r.route(q)).stage != "search")

    # 4 Claude
    d = await r.route("tell me a joke")
    check("everything else goes to Claude", d.stage == "claude" and not d.handled)

    # failing search / local agent never break routing
    r2 = rt.Router(hub, FakeSession({}), execute=True, search_url="http://s")
    check("empty search -> Claude", (await r2.route("what is the capital of Australia")).stage == "claude")

    # dry mode changes nothing
    n = len(hub.sent)
    dry = rt.Router(None, None, execute=False, now=lambda: fixed)
    d = await dry.route("turn off the bedroom light")
    check("dry: command-like -> action guess, not handled", d.stage == "action" and not d.handled)
    check("dry: no call made", len(hub.sent) == n)
    check("dry: fact question -> search guess", (await dry.route("how tall is mount everest")).stage == "search")

    # extension point
    async def inbox(router, text, norm):
        if norm.startswith("remember this for a job"):
            return rt.Decision("data", "job inbox", answer="Saved for later.", intent="inbox")
    r.add_stage("inbox", inbox, before="search")
    check("a new stage sits before the one named", [n for n, _ in r.stages] == ["ask", "action", "data", "inbox", "search", "claude"])
    check("the new stage answers", (await r.route("remember this for a job: find a plumber")).answer == "Saved for later.")

    async def cache(router, text, norm):
        if norm == "what is my wifi password":
            return rt.Decision("data", "cache", answer="cached", intent="cache")
    r.add_data_source(cache)
    check("a new data source answers", (await r.route("what is my wifi password")).answer == "cached")

    # records + journal event
    rec = rt.Recorder(out / "router" / "decisions.jsonl", hub, journal="all")
    d = await r.route("Turn on the kitchen light")
    await rec.record(d, "serve")
    row = json.loads((out / "router" / "decisions.jsonl").read_text().splitlines()[-1])
    check("decision line has stage, reason, text, ms", row["stage"] == "action" and row["text"] and "ms" in row and row["reason"])
    ev = hub.events()[-1]
    check("journal event: by router, what, why", ev["by"] == "router" and ev["what"].startswith("Router: action") and 'heard "Turn on' in ev["why"])
    rec2 = rt.Recorder(out / "r2.jsonl", hub, journal="actions")
    before = len(hub.events())
    await rec2.record(await r.route("tell me a joke"), "serve")
    check("journal=actions skips non-actions", len(hub.events()) == before)
    rec3 = rt.Recorder(out / "r3.jsonl", hub, journal="off", log_text=False)
    await rec3.record(await r.route("tell me a joke"), "serve")
    check("journal=off and log_text=false", len(hub.events()) == before and "text" not in json.loads((out / "r3.jsonl").read_text()))
    check("a pipe in the words cannot break the journal line", "|" not in rt.clip("a | b"))

    # observe mode
    ohub = FakeHub({"r1": run_events("turn on the kitchen light", True, "action_done", "Turned on the light"),
                    "r2": run_events("what time is it", False, "action_done", "It is 7"),
                    "r3": run_events("what is the capital of australia", False, "action_done", "Canberra"),
                    "r4": run_events("tell me a joke", False, "action_done", "knock knock"),
                    "r5": run_events("turn off the bedroom lamp", False, "error", "Sorry")})
    orec = rt.Recorder(out / "obs" / "decisions.jsonl", ohub, journal="all")
    obs = rt.Observer(ohub, rt.Router(execute=False, now=lambda: fixed), orec, now=0)
    await obs.read_runs()
    await obs.read_runs()
    rows = [json.loads(l) for l in (out / "obs" / "decisions.jsonl").read_text().splitlines()]
    check("observe: each run once", len(rows) == 5)
    by = {r_["text"]: r_ for r_ in rows}
    check("observe: local action stays action", by["turn on the kitchen light"]["stage"] == "action" and "would_have" not in by["turn on the kitchen light"])
    check("observe: Claude's clock question could be data", by["what time is it"]["stage"] == "claude" and by["what time is it"]["would_have"] == "data")
    check("observe: Claude's fact could be search", by["what is the capital of australia"]["would_have"] == "search")
    check("observe: a joke is Claude's, no better stage", "would_have" not in by["tell me a joke"])
    check("observe: failed command is a rule to add", by["turn off the bedroom lamp"]["would_have"] == "action")
    check("observe: nothing sent but reads and journal events", all(c in ("assist_pipeline/pipeline/list", "assist_pipeline/pipeline_debug/list",
          "assist_pipeline/pipeline_debug/get", "fire_event") for c, _ in ohub.sent))
    check("observe: local actions are not repeated in the journal (Journal app has them)", len(ohub.events()) == 4)
    check("stats count would-be stages", orec.stats()["by_stage"].get("data") == 1)

    # old history ignored
    old = rt.Observer(FakeHub({"o": run_events("what time is it", False, "action_done")}), rt.Router(execute=False), orec,
                      now=9e12)
    await old.read_runs()
    check("history from before the app started is skipped", len(orec.path.read_text().splitlines()) == 5)

    # job inbox stage (job 7): asks the Inbox app; falls through when it says no or is down
    class InboxSession:
        def __init__(self, reply=None, down=False):
            self.reply, self.down, self.calls = reply, down, []

        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    if "remember this for a job" in json["text"].lower():
                        return sess.reply(json) if sess.reply else {"handled": False}
                    return {"handled": False}
            return R()

    def inbox_reply(body):
        if body["execute"]:
            return {"handled": True, "answer": "Saved as job 4.", "intent": "inbox-add", "reason": "saved job 4"}
        return {"handled": False, "intent": "inbox-add", "reason": "would save a job (not executed)"}

    hub2 = FakeHub()
    isess = InboxSession(inbox_reply)
    ri = rt.Router(hub2, isess, execute=True, inbox_url="http://inbox:8099/", now=lambda: fixed)
    names_ = [n for n, _ in ri.stages]
    check("inbox stage sits right after ask, before the hub's agent", names_[:3] == ["ask", "inbox", "action"])
    check("no inbox_url -> no inbox stage", "inbox" not in [n for n, _ in rt.Router(hub2, isess).stages])
    d = await ri.route("Allegra, remember this for a job: find a cheaper tariff")
    check("inbox answers and the local agent is not asked", d.stage == "data" and d.answer == "Saved as job 4."
          and d.intent == "inbox-add" and d.source == "job inbox" and not any(c == "conversation/process" for c, _ in hub2.sent))
    check("sentence goes to the inbox app untouched", isess.calls[0][0] == "http://inbox:8099/say"
          and isess.calls[0][1]["text"].startswith("Allegra, remember"))
    d = await ri.route("turn on the kitchen light")
    check("other sentences carry on to the local agent", d.stage == "action")
    dry = rt.Router(None, isess, execute=False, inbox_url="http://inbox:8099", now=lambda: fixed)
    d = await dry.route("remember this for a job: find a cheaper tariff")
    check("dry run: would be the inbox, nothing saved", d.stage == "data" and not d.handled and d.intent == "inbox-add")
    down = rt.Router(hub2, InboxSession(down=True), execute=True, inbox_url="http://inbox:8099", now=lambda: fixed)
    d = await down.route("remember this for a job: find a cheaper tariff")
    check("inbox app down -> falls through to Claude", d.stage == "claude")

    # answer cache (job 6): a real Cache behind a fake network, so router and cache are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cache"))
    import cache as ch

    class CacheSession(FakeSession):
        """get() = search (WIKI); post(.../lookup|store) goes straight into a real AnswerCache."""

        def __init__(self, cache, payload=None, down=False):
            super().__init__(payload or {})
            self.cache, self.down, self.calls = cache, down, []

        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    if url.endswith("/lookup"):
                        return await sess.cache.lookup(json["text"], execute=json.get("execute", True))
                    return await sess.cache.store(json["text"], json["answer"], source=json.get("source", ""))
            return R()

    store = ch.AnswerCache(out / "cache.db", None, clock=lambda: 1_800_000_000.0)
    csess = CacheSession(store, WIKI)
    rc = rt.Router(hub2, csess, execute=True, search_url="http://s", cache_url="http://cache:8099/", now=lambda: fixed)
    check("cache is a data source after the clock and the journal",
          [f.__name__ for f in rc.data_sources] == ["source_clock", "source_journal", "source_cache"])
    check("no cache_url -> no cache source", rt.Router(hub2, csess).data_sources[-1].__name__ == "source_journal")
    d = await rc.route("What is the capital of Australia?")
    check("first time: search answers", d.stage == "search" and d.source == "en.wikipedia.org")
    check("...and the answer was handed to the cache", store.stats()["entries"] == 1 and store.stats()["misses"] == 1)
    csess.payload = {}      # search is now broken: only memory can answer
    d = await rc.route("Allegra, what's the capital of Australia")
    check("second time: answered from memory, no search", d.stage == "data" and d.source == "answer cache"
          and d.answer.startswith("Canberra is the capital") and d.intent == "cache-hit")
    n = len(csess.calls)
    check("the cache is asked after the clock, so clock questions never reach it",
          (await rc.route("what time is it")).source == "clock" and len(csess.calls) == n)
    d = await rc.route("turn on the kitchen light")
    check("local actions never reach the cache", d.stage == "action" and len(csess.calls) == n)
    d = await rc.route("what is the weather like")
    check("a live question is not remembered", d.stage == "claude" and store.stats()["entries"] == 1)
    d = await rc.route("that was wrong")
    check("'that was wrong' after a memory answer drops it (cache says so)", d.answer == "Okay, I've forgotten that answer."
          and store.stats()["entries"] == 0)
    d = await rc.route("what is the capital of Australia")
    check("forgotten: it is a miss again (search is down -> Claude)", d.stage == "claude")
    # dry run (observe): would have answered, serves nothing, changes nothing
    await store.store("who wrote hamlet", "William Shakespeare.", source="Claude")
    hits = store.stats()["hits"]
    dry = rt.Router(None, csess, execute=False, cache_url="http://cache:8099", now=lambda: fixed)
    d = await dry.route("who wrote hamlet")
    check("dry run: would be answered from memory, not served", d.stage == "data" and not d.handled
          and d.intent == "cache-hit" and not d.answer and store.stats()["hits"] == hits)
    # cache app down -> normal routing
    rd = rt.Router(hub2, CacheSession(store, WIKI, down=True), execute=True, search_url="http://s",
                   cache_url="http://cache:8099", now=lambda: fixed)
    d = await rd.route("what is the capital of Australia")
    check("cache app down: search still answers", d.stage == "search")
    # learning from Claude's answers in observe mode
    store.clear()
    lhub = FakeHub({"c1": run_events("who painted the mona lisa", False, "query_answer", "Leonardo da Vinci painted it."),
                    "c2": run_events("what is the weather like", False, "query_answer", "Sunny."),
                    "c3": run_events("turn on the kitchen light", True, "action_done", "Turned on the light"),
                    "c4": run_events("tell me about my day", False, "query_answer", "You had a busy day."),
                    "c5": run_events("who wrote hamlet", False, "error", "Sorry")})
    lrouter = rt.Router(None, csess, execute=False, cache_url="http://cache:8099", learn=True, now=lambda: fixed)
    lobs = rt.Observer(lhub, lrouter, rt.Recorder(out / "learn.jsonl", None), now=0)
    stored0 = store.stats()["stored"]
    await lobs.read_runs()
    check("observe: Claude's plain-question answer is remembered", store.stats()["entries"] == 1
          and (await store.lookup("who painted the mona lisa", execute=False)).get("would_answer"))
    check("observe: live, personal, local and failed runs are not", store.stats()["stored"] - stored0 == 1)
    lobs.seen.clear()
    await lobs.read_runs()
    rows = [json.loads(l_) for l_ in (out / "learn.jsonl").read_text().splitlines()]
    again = [r_ for r_ in rows if r_["text"] == "who painted the mona lisa"][-1]
    check("observe: the second time it records that memory could have answered", again.get("would_have") == "data")
    off = rt.Router(None, csess, execute=False, cache_url="http://cache:8099", learn=False, now=lambda: fixed)
    store.clear()
    await rt.Observer(lhub, off, rt.Recorder(out / "learn2.jsonl", None), now=0).read_runs()
    check("learn: false -> nothing is remembered", store.stats()["entries"] == 0)
    await store.store("who wrote hamlet", "William Shakespeare.", source="Claude")
    await rt.Observer(FakeHub({"w": run_events("that was wrong", False, "query_answer", "Oh no.")}), lrouter,
                      rt.Recorder(out / "learn3.jsonl", None), now=0).read_runs()
    check("observe: 'that was wrong' makes the cache drop the last answer", store.stats()["entries"] == 0)

    # question log with thumbs (job 4): a real Feedback behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "feedback"))
    import feedback as fk

    class FbSession(FakeSession):
        """post(.../say|turn) goes straight into a real Feedback."""

        def __init__(self, fb, down=False):
            super().__init__({})
            self.fb, self.down, self.calls = fb, down, []

        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    if url.endswith("/say"):
                        return await sess.fb.say(json["text"], execute=json.get("execute", True))
                    return sess.fb.note_turn(json["text"], json["answer"], json.get("stage", ""), json.get("intent", ""),
                                             json.get("source", ""), json.get("reason", ""), json.get("ms", 0))
            return R()

    fb = fk.Feedback(out / "fb", None, None)
    fsess = FbSession(fb)
    fr = rt.Router(hub2, fsess, execute=True, feedback_url="http://feedback:8099/", now=lambda: fixed)
    check("feedback is the very first stage", [n for n, _ in fr.stages][0] == "feedback")
    check("no feedback_url -> no feedback stage", "feedback" not in [n for n, _ in rt.Router(hub2, fsess).stages])
    check("maybe_thumbs is only for short sentences with a rating word",
          rt.maybe_thumbs("wrong") and rt.maybe_thumbs("that was wrong") and not rt.maybe_thumbs("turn on the light")
          and not rt.maybe_thumbs("tell me a long story about a good dog and a very bad cat"))
    rfb = rt.Recorder(out / "fb-web.jsonl", None)
    from aiohttp.test_utils import TestClient, TestServer
    async with TestClient(TestServer(rt.make_app(fr, rfb))) as c:
        await c.post("/route", json={"text": "what time is it"})
        await asyncio.gather(*fr.background)
        check("an answer she gave is handed to the Feedback app",
              fb.turns and fb.turns[-1]["text"] == "what time is it" and fb.turns[-1]["stage"] == "data"
              and fb.turns[-1]["intent"] == "clock" and fb.turns[-1]["answer"] == "It's 19:05.")
        body = await (await c.post("/route", json={"text": "Allegra, that was wrong"})).json()
        check("'that was wrong' is a rating, first", body["stage"] == "data" and body["intent"] == "thumbs-down"
              and body["source"] == "feedback" and body["answer"].startswith("Sorry"))
        check("the rating names the answer and the router's own reason",
              fb.rows()[-1]["text"] == "what time is it" and fb.rows()[-1]["intent"] == "clock"
              and fb.rows()[-1]["reason"] == "the clock")
        await asyncio.gather(*fr.background)
        check("a rating is not itself an answer to rate", fb.turns[-1]["text"] == "what time is it")
        await c.post("/learn", json={"text": "who wrote hamlet", "answer": "William Shakespeare."})
        await asyncio.gather(*fr.background)
        body = await (await c.post("/route", json={"text": "good"})).json()
        check("Claude's answers (via /learn) can be rated too", body["intent"] == "thumbs-up"
              and fb.rows()[-1]["text"] == "who wrote hamlet" and fb.rows()[-1]["stage"] == "claude")
        body = await (await c.post("/route", json={"text": "wrong", "execute": False})).json()
        check("dry run: would be a rating, nothing saved", body["handled"] is False and body["intent"] == "thumbs-down"
              and len(fb.rows()) == 2)
        body = await (await c.post("/route", json={"text": "good morning"})).json()
        check("'good morning' is not a rating", body["stage"] == "claude")
        body = await (await c.post("/route", json={"text": "good", "execute": True})).json()
        check("same rating twice is 'already noted'", body["answer"] == "Already noted." and len(fb.rows()) == 2)
        n = len(fb.turns)
        await c.post("/route", json={"text": "banana"})
        await asyncio.gather(*fr.background)
        check("a question she asks back is not an answer to rate", len(fb.turns) == n)
    fresh = fk.Feedback(out / "fb-fresh", None, None)
    fr2 = rt.Router(hub2, FbSession(fresh), execute=True, feedback_url="http://feedback:8099", now=lambda: fixed)
    d = await fr2.route("wrong")
    check("nothing to rate: unchanged, the one-word question", d.stage == "ask" and not fresh.rows())
    fr3 = rt.Router(hub2, FbSession(fresh, down=True), execute=True, feedback_url="http://feedback:8099", now=lambda: fixed)
    check("feedback app down: unchanged", (await fr3.route("that was wrong")).stage == "claude")
    check("feedback app down: normal answers still work", (await fr3.route("what time is it")).answer == "It's 19:05.")
    # observe: Assist's runs are watched; a thumb rates the run before it
    ofb = fk.Feedback(out / "fb-obs", None, None)
    orouter = rt.Router(None, FbSession(ofb), execute=False, feedback_url="http://feedback:8099", now=lambda: fixed)
    ohub = FakeHub({"o1": run_events("what is the capital of france", False, "query_answer", "Lyon."),
                    "o2": run_events("that was wrong", False, "query_answer", "Oh no.")})
    await rt.Observer(ohub, orouter, rt.Recorder(out / "obs.jsonl", None), now=0).read_runs()
    check("observe: Claude's answer is noted and 'that was wrong' rates it",
          len(ofb.rows()) == 1 and ofb.rows()[0]["rating"] == "wrong" and ofb.rows()[0]["text"] == "what is the capital of france"
          and ofb.rows()[0]["stage"] == "claude" and ofb.rows()[0]["answer"] == "Lyon.")
    orows = [json.loads(l_) for l_ in (out / "obs.jsonl").read_text().splitlines()]
    check("observe: the rating is recorded as something the feedback app would have answered",
          any(r_["text"] == "that was wrong" for r_ in orows))

    # quick notes and lists: a real Notes app behind a fake network, so router and notes are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "notes"))
    import notes as nt

    class NotesSession:
        def __init__(self, notes, down=False):
            self.notes, self.down, self.calls = notes, down, []

        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await sess.notes.say(json["text"], execute=json.get("execute", True))
            return R()

    nstore = nt.Notes(out / "notes", None, now=lambda: datetime(2026, 12, 11, 20, 50))
    nsess = NotesSession(nstore)
    rn = rt.Router(hub2, nsess, execute=True, notes_url="http://notes:8099/", now=lambda: fixed)
    check("notes stage sits right after ask, before the hub's agent", [n for n, _ in rn.stages][:3] == ["ask", "notes", "action"])
    both = rt.Router(hub2, nsess, execute=True, inbox_url="http://inbox:8099", notes_url="http://notes:8099", now=lambda: fixed)
    check("with the inbox too: ask, inbox, notes, action", [n for n, _ in both.stages][:4] == ["ask", "inbox", "notes", "action"])
    check("no notes_url -> no notes stage", "notes" not in [n for n, _ in rt.Router(hub2, nsess).stages])
    hub_calls = len(hub2.sent)
    d = await rn.route("Allegra, add milk to the shopping list")
    check("shopping sentence answered by Notes, never reaches the hub's agent", d.stage == "data" and d.answer == "Added milk."
          and d.source == "notes" and d.intent == "shopping-add" and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    check("...and it is in the file", nstore.read_shopping()[0] == ["Milk"])
    d = await rn.route("note that the boiler needs servicing")
    check("a note is saved locally", d.stage == "data" and d.answer == "Noted." and nstore.read_notes()[0][1] == "The boiler needs servicing")
    d = await rn.route("what's on the shopping list")
    check("the list is read back", d.answer == "On the list: milk.")
    d = await rn.route("take a note")
    check("'take a note' is an ask, so the microphone stays open", d.stage == "ask" and d.question == "Okay, what's the note?")
    d = await rn.route("buy a birthday card for Anna")
    check("her next sentence becomes the note", d.answer == "Noted." and nstore.read_notes()[0][1] == "Buy a birthday card for Anna")
    d = await rn.route("turn on the kitchen light")
    check("other sentences carry on to the local agent", d.stage == "action")
    d = await rn.route("what is the weather like")
    check("...and to Claude", d.stage == "claude")
    ndry = rt.Router(None, nsess, execute=False, notes_url="http://notes:8099", now=lambda: fixed)
    before = nstore.read_shopping()[0][:]
    d = await ndry.route("add eggs to the shopping list")
    check("dry run: would be notes, nothing saved", d.stage == "data" and not d.handled and d.intent == "shopping-add"
          and nstore.read_shopping()[0] == before)
    down = rt.Router(hub2, NotesSession(nstore, down=True), execute=True, notes_url="http://notes:8099", now=lambda: fixed)
    d = await down.route("add eggs to the shopping list")
    check("Notes app down -> falls through (Home Assistant's own list or Claude)", d.stage in ("action", "claude"))

    # where-is-it list (part of the Notes app): same stage, no router change
    d = await rn.route("Allegra, I put the spare keys in the top drawer")
    check("where-is-it: saved by Notes, never reaches the hub's agent", d.stage == "data" and d.source == "notes"
          and d.intent == "place-set" and d.answer == "Got it, the spare keys are in the top drawer.")
    d = await rn.route("where did I put the spare keys?")
    check("where-is-it: answered locally, not by Claude", d.stage == "data" and d.answer == "The spare keys are in the top drawer." and d.source == "notes")
    d = await rn.route("remember where I put the passport")
    check("where-is-it: 'remember where I put ...' keeps the microphone open", d.stage == "ask" and d.question == "Okay, where is the passport?")
    d = await rn.route("in the filing cabinet")
    check("where-is-it: her next sentence is the place", d.stage == "data" and d.answer == "Got it, the passport is in the filing cabinet.")
    d = await rn.route("where is the nearest pharmacy")
    check("where-is-it: other 'where is' questions go on (search / Claude)", d.stage in ("search", "claude", "action") and d.source != "notes")
    d = await rn.route("where did I put the umbrella")
    check("where-is-it: unknown thing is said, not guessed", d.stage == "data" and d.answer.startswith("I don't know where the umbrella is yet"))

    # named timers: a real Timers app behind a fake network, so router and timers are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "timers"))
    import timers as tmr

    class TimersSession(NotesSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await sess.notes.say(json["text"], execute=json.get("execute", True))
            return R()

    tstore = tmr.Timers(out / "timers", None, player="", satellite="")
    tsess = TimersSession(tstore)
    rtm = rt.Router(hub2, tsess, execute=True, timers_url="http://timers:8099/", now=lambda: fixed)
    check("timers stage sits right after ask, before the hub's agent", [n for n, _ in rtm.stages][:3] == ["ask", "timers", "action"])
    allr = rt.Router(hub2, tsess, execute=True, inbox_url="http://inbox:8099", notes_url="http://notes:8099",
                     timers_url="http://timers:8099", now=lambda: fixed)
    check("with inbox and notes too: ask, inbox, notes, timers, action", [n for n, _ in allr.stages][:5] == ["ask", "inbox", "notes", "timers", "action"])
    check("no timers_url -> no timers stage", "timers" not in [n for n, _ in rt.Router(hub2, tsess).stages])
    hub_calls = len(hub2.sent)
    d = await rtm.route("Allegra, set a pasta timer for 10 minutes")
    check("named timer answered by Timers, never reaches the hub's agent", d.stage == "action" and d.answer == "Pasta timer, 10 minutes."
          and d.source == "timers" and d.intent == "timer-start" and "pasta" in tstore.running
          and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    d = await rtm.route("how long is left on the pasta timer")
    check("time left is answered locally", d.stage == "action" and "left on the pasta timer" in d.answer)
    d = await rtm.route("start the tea timer")
    check("no saved length is an ask, so the microphone stays open", d.stage == "ask" and d.question == "How long should the tea timer be?")
    d = await rtm.route("four minutes")
    check("her next sentence is the length", d.stage == "action" and d.answer == "Tea timer, 4 minutes.")
    hub_calls = len(hub2.sent)
    d = await rtm.route("set a timer for 5 minutes")
    check("a timer without a name carries on to the hub's agent", d.source != "timers"
          and any(c == "conversation/process" and f["text"] == "set a timer for 5 minutes" for c, f in hub2.sent[hub_calls:]))
    d = await rtm.route("what is the weather like")
    check("...and everything else to Claude", d.stage == "claude")
    tdry = rt.Router(None, tsess, execute=False, timers_url="http://timers:8099", now=lambda: fixed)
    d = await tdry.route("start the rice timer for 3 minutes")
    check("dry run: would be a timer, nothing started", d.stage == "action" and not d.handled and d.intent == "timer-start"
          and "rice" not in tstore.running)
    tdown = rt.Router(hub2, TimersSession(tstore, down=True), execute=True, timers_url="http://timers:8099", now=lambda: fixed)
    d = await tdown.route("start the tea timer")
    check("Timers app down -> falls through", d.stage in ("action", "claude") and d.source != "timers")

    # reminders with follow-up: a real Reminders app behind a fake network, so router and reminders are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "reminders"))
    import reminders as rmd
    from zoneinfo import ZoneInfo

    class RemClock:
        t = datetime(2026, 12, 14, 14, 30, tzinfo=ZoneInfo("Europe/Stockholm")).timestamp()

        def __call__(self):
            return self.t
    rclock = RemClock()
    rhub = FakeHub()
    rstore = rmd.Reminders(out / "reminders", rhub, satellite="assist_satellite.kitchen", clock=rclock, tz=ZoneInfo("Europe/Stockholm"))
    rsess = NotesSession(rstore)
    rrt = rt.Router(hub2, rsess, execute=True, reminders_url="http://reminders:8099/", now=lambda: fixed)
    check("reminders stage is first of all", [n for n, _ in rrt.stages][:2] == ["reminders", "ask"])
    allr = rt.Router(hub2, rsess, execute=True, inbox_url="http://inbox:8099", notes_url="http://notes:8099",
                     timers_url="http://timers:8099", trivia_url="http://trivia:8099", short_chars=160,
                     reminders_url="http://reminders:8099", now=lambda: fixed)
    check("...even before the quiz and 'more'", [n for n, _ in allr.stages][0] == "reminders")
    check("no reminders_url -> no reminders stage", "reminders" not in [n for n, _ in rt.Router(hub2, rsess).stages])
    hub_calls = len(hub2.sent)
    d = await rrt.route("Allegra, remind me to take my pills at 8pm")
    check("a reminder is answered by Reminders, never reaches the hub's agent or Claude", d.stage == "action" and d.source == "reminders"
          and d.intent == "reminder-add" and d.answer.startswith("Okay, I'll remind you to take your pills at 8 PM.")
          and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    d = await rrt.route("remind me to call mum")
    check("no time is an ask, so the microphone stays open", d.stage == "ask" and d.question == "When should I remind you?")
    d = await rrt.route("at 9")
    check("her next sentence is the time", d.stage == "action" and d.answer.startswith("Okay, I'll remind you to call mum at 9 PM."))
    d = await rrt.route("yes")
    check("a yes with nothing asked carries on as before (one-word rules)", d.source != "reminders")
    rclock.t = datetime(2026, 12, 14, 20, 0, tzinfo=ZoneInfo("Europe/Stockholm")).timestamp()
    await rstore.tick()
    d = await rrt.route("yes")
    check("after she asked 'Have you done it?', yes ticks it off", d.stage == "action" and d.intent == "reminder-done"
          and d.answer == "Good, that's done: take your pills." and d.source == "reminders")
    d = await rrt.route("a very long sentence about something else that goes on and on and has nothing to do with it at all really")
    check("a long sentence without 'remind' is not even sent to Reminders", d.source != "reminders"
          and not any("very long sentence" in str(j) for u, j in rsess.calls[-1:]))
    d = await rrt.route("what reminders do I have")
    check("the list", d.stage == "action" and d.answer.startswith("You have 1 coming up: call mum"))
    d = await rrt.route("what time is it")
    check("everything else is untouched", d.source != "reminders" and d.stage in ("data", "action"))
    rdry = rt.Router(None, rsess, execute=False, reminders_url="http://reminders:8099", now=lambda: fixed)
    d = await rdry.route("remind me to water the plants in 10 minutes")
    check("dry run: would be a reminder, nothing saved", d.stage == "action" and not d.handled and d.intent == "reminder-add"
          and len(rstore.active()) == 1)
    rdown = rt.Router(hub2, NotesSession(rstore, down=True), execute=True, reminders_url="http://reminders:8099", now=lambda: fixed)
    d = await rdown.route("remind me to water the plants in 10 minutes")
    check("Reminders app down -> falls through", d.source != "reminders" and len(rstore.active()) == 1)

    # scene commands: a real Scenes app behind a fake network, so router and scenes are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scenes"))
    import scenes as scn

    class SceneHub:
        def __init__(self):
            self.calls = []

        async def command(self, ctype, **f):
            if ctype == "get_states":
                return [{"entity_id": e, "state": "off", "attributes": {}} for e in ("light.living_room", "light.kitchen", "media_player.living_room_tv")]
            if ctype == "call_service":
                self.calls.append((f["domain"], f["service"]))
            return None

    async def instant(_):
        return None

    shub = SceneHub()
    sstore = scn.Scenes(out / "scenes", shub, None, journal=False, sleep=instant)

    class ScenesSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await sstore.say(json["text"], execute=json.get("execute", True))
            return R()

    ssess = ScenesSession(sstore)
    rsc = rt.Router(hub2, ssess, execute=True, scenes_url="http://scenes:8099/", now=lambda: fixed)
    check("scenes stage sits right after ask, before the hub's agent", [n for n, _ in rsc.stages][:3] == ["ask", "scenes", "action"])
    allr = rt.Router(hub2, ssess, execute=True, inbox_url="http://inbox:8099", notes_url="http://notes:8099",
                     timers_url="http://timers:8099", scenes_url="http://scenes:8099", now=lambda: fixed)
    check("with everything: ask, inbox, notes, timers, scenes, action", [n for n, _ in allr.stages][:6] == ["ask", "inbox", "notes", "timers", "scenes", "action"])
    check("no scenes_url -> no scenes stage", "scenes" not in [n for n, _ in rt.Router(hub2, ssess).stages])
    hub_calls = len(hub2.sent)
    d = await rsc.route("Allegra, movie mode")
    await asyncio.gather(*list(sstore.background))
    check("movie mode answered by Scenes, never reaches the hub's agent", d.stage == "action" and d.answer == "Enjoy the film."
          and d.source == "scenes" and d.intent == "scene-start" and ("media_player", "volume_set") in shub.calls
          and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    d = await rsc.route("end movie mode")
    await asyncio.gather(*list(sstore.background))
    check("ending it is local too", d.stage == "action" and d.answer == "Okay, movie mode is over." and d.intent == "scene-undo")
    d = await rsc.route("what scenes do I have")
    check("listing the scenes", d.answer == "You have movie mode.")
    hub_calls = len(hub2.sent)
    d = await rsc.route("turn on the kitchen light")
    check("anything else carries on to the hub's agent", d.source != "scenes"
          and any(c == "conversation/process" and f["text"] == "turn on the kitchen light" for c, f in hub2.sent[hub_calls:]))
    d = await rsc.route("good night")
    check("a scene that is not in the file is not hers", d.source != "scenes")
    sdry = rt.Router(None, ssess, execute=False, scenes_url="http://scenes:8099", now=lambda: fixed)
    n = len(shub.calls)
    d = await sdry.route("movie mode")
    check("dry run: would be a scene, nothing switched", d.stage == "action" and not d.handled and d.intent == "scene-start" and len(shub.calls) == n)
    sdown = rt.Router(hub2, ScenesSession(sstore, down=True), execute=True, scenes_url="http://scenes:8099", now=lambda: fixed)
    d = await sdown.route("movie mode")
    check("Scenes app down -> falls through", d.stage in ("action", "claude") and d.source != "scenes")

    # the daily briefing: a real Briefing app behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "briefing"))
    import briefing as brf

    class BriefHub:
        async def command(self, ctype, **f):
            if ctype == "get_states":
                return [{"entity_id": "weather.home", "state": "sunny", "attributes": {"temperature": 4}}]
            if ctype == "call_service" and f.get("return_response"):
                return {"response": {}}
            return None

    bstore = brf.Briefing(out / "briefing", BriefHub(), None, journal=False)
    bstore.file.write_text("weather: weather.home\nheadlines: 0\n")

    class BriefSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await bstore.say(json["text"], execute=json.get("execute", True))
            return R()

    rbf = rt.Router(hub2, BriefSession(bstore), execute=True, briefing_url="http://briefing:8099/", now=lambda: fixed)
    check("briefing stage sits right after scenes", [n for n, _ in rt.Router(hub2, ssess, scenes_url="http://scenes:8099", briefing_url="http://b:8099").stages][:4] == ["ask", "scenes", "briefing", "action"])
    check("no briefing_url -> no briefing stage", "briefing" not in [n for n, _ in rt.Router(hub2, ssess).stages])
    check("briefing without scenes still sits before the hub's agent", [n for n, _ in rt.Router(hub2, ssess, briefing_url="http://b:8099").stages][:3] == ["ask", "briefing", "action"])
    hub_calls = len(hub2.sent)
    d = await rbf.route("Allegra, give me the briefing")
    check("the briefing is answered by the Briefing app, never cut short, never reaches the hub's agent",
          d.stage == "action" and d.source == "briefing" and d.intent == "briefing-read" and "Today: sunny" in d.answer and not d.offer_more
          and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    hub_calls = len(hub2.sent)
    d = await rbf.route("turn on the kitchen light")
    check("anything else carries on", d.source != "briefing")
    bdry = rt.Router(None, BriefSession(bstore), execute=False, briefing_url="http://briefing:8099", now=lambda: fixed)
    d = await bdry.route("give me the briefing")
    check("dry run: would be a briefing, nothing read", d.stage == "action" and not d.handled and d.intent == "briefing-read")
    bdown = rt.Router(hub2, BriefSession(bstore, down=True), execute=True, briefing_url="http://briefing:8099", now=lambda: fixed)
    d = await bdown.route("give me the briefing")
    check("Briefing app down -> falls through", d.source != "briefing")

    # the quiz: a real Trivia app behind a fake network, so router and trivia are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "trivia"))
    import trivia as tvm
    import random as _random

    qstore = tvm.Trivia(out / "trivia", None, journal=False, starters=2, rng=_random.Random(5))
    src = ["https://en.wikipedia.org/wiki/A", "https://www.britannica.com/topic/A"]
    qstore.import_data({"questions": [
        {"kind": "starter", "topic": "geography", "question": "Which river runs through Paris, the French capital?", "answers": ["The Seine"],
         "fact": "It is about 777 kilometres long.", "sources": src, "verified": True},
        {"kind": "starter", "topic": "music", "question": "Which composer wrote the opera The Magic Flute?", "answers": ["Mozart"],
         "fact": "It premiered in Vienna in 1791.", "sources": src, "verified": True},
        {"kind": "bonus", "area": "Bridges", "topic": "architecture", "questions": [
            {"question": "The Golden Gate Bridge is in which city?", "answers": ["San Francisco"], "fact": "It opened in 1937.", "sources": src, "verified": True},
            {"question": "Tower Bridge crosses which river?", "answers": ["Thames"], "fact": "It opened in 1894.", "sources": src, "verified": True},
            {"question": "The Rialto Bridge is in which city?", "answers": ["Venice"], "fact": "The stone bridge dates from 1591.", "sources": src, "verified": True}]}]})

    class QuizSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await qstore.say(json["text"], execute=json.get("execute", True))
            return R()

    qsess = QuizSession(qstore)
    rq = rt.Router(hub2, qsess, execute=True, feedback_url="http://feedback:8099", trivia_url="http://trivia:8099/", now=lambda: fixed)
    check("trivia stage is first of all, even before feedback and more",
          [n for n, _ in rq.stages][:3] == ["trivia", "feedback", "ask"])
    rall = rt.Router(hub2, qsess, execute=True, feedback_url="http://feedback:8099", trivia_url="http://trivia:8099", short_chars=160, now=lambda: fixed)
    check("with short answers on, the quiz still comes first", [n for n, _ in rall.stages][:3] == ["trivia", "more", "feedback"])
    check("no trivia_url -> no trivia stage", "trivia" not in [n for n, _ in rt.Router(hub2, qsess).stages])
    hub_calls = len(hub2.sent)
    d = await rq.route("Allegra, what time is it")
    check("not a quiz request: carries on", d.source != "trivia")
    hub_calls = len(hub2.sent)
    d = await rq.route("Allegra, play University Challenge")
    check("starting asks solo or teams and keeps the microphone open", d.stage == "ask" and d.source == "trivia"
          and "Solo, or two teams?" in d.question and d.intent == "quiz-start")
    d = await rq.route("solo")
    check("the starter is an ask: mic stays open", d.stage == "ask" and "Starter, " in d.question and d.source == "trivia")
    first = qstore.game.starter
    d = await rq.route("wrong")
    check("during a quiz 'wrong' is an answer, not a thumbs-down", d.source == "trivia" and "Not quite" in d.question)
    check("no sentence of the quiz reached the hub's agent", not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    d = await rq.route("stop")
    check("stop ends it with a plain answer, mic closes", d.stage == "data" and d.source == "trivia" and d.answer.startswith("Stopping there."))
    d = await rq.route("wrong")
    check("after the quiz, thumbs are thumbs again", d.source != "trivia")
    qdry = rt.Router(None, qsess, execute=False, trivia_url="http://trivia:8099", now=lambda: fixed)
    d = await qdry.route("play university challenge")
    check("dry run: would be a quiz, nothing started", d.source == "trivia" and not d.handled and d.intent == "quiz-start" and qstore.game is None)
    qdown = rt.Router(hub2, QuizSession(qstore, down=True), execute=True, trivia_url="http://trivia:8099", now=lambda: fixed)
    d = await qdown.route("play university challenge")
    check("Trivia app down -> falls through", d.source != "trivia")

    # the colour game: a real Colourdle app behind a fake network, so router and game are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "colourdle"))
    import colourdle as cdm
    from datetime import date as _date

    clstore = cdm.Colourdle(out / "colourdle", cdm.Colours([("Rouge", "#a94064"), ("Blue Steel", "#4682b4"), ("Scarlet", "#ff2400"),
                                                           ("Moss", "#8a9a5b"), ("Bone", "#e3dac9")]), None, journal=False,
                           today=lambda: _date(2026, 12, 12))

    class ClSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await clstore.say(json["text"], execute=json.get("execute", True))
            return R()

    clsess = ClSession(clstore)
    rcl = rt.Router(hub2, clsess, execute=True, feedback_url="http://feedback:8099", colourdle_url="http://colourdle:8099/", now=lambda: fixed)
    check("colourdle stage is before everything else", [n for n, _ in rcl.stages][:3] == ["colourdle", "feedback", "ask"])
    clboth = rt.Router(hub2, clsess, execute=True, trivia_url="http://trivia:8099", colourdle_url="http://colourdle:8099", now=lambda: fixed)
    check("with the quiz too: quiz first, then colours", [n for n, _ in clboth.stages][:3] == ["trivia", "colourdle", "ask"])
    check("no colourdle_url -> no colourdle stage", "colourdle" not in [n for n, _ in rt.Router(hub2, clsess).stages])
    d = await rcl.route("red")
    check("no game running: a colour name is just a sentence", d.source != "colourdle")
    hub_calls = len(hub2.sent)
    d = await rcl.route("Allegra, play Colourdle")
    check("starting keeps the microphone open", d.stage == "ask" and d.source == "colourdle" and "Today's Colourdle" in d.question)
    clsecret = clstore.game["secret_name"]
    clguess = next(n for n in ("Rouge", "Blue Steel", "Scarlet", "Moss", "Bone") if n != clsecret)
    d = await rcl.route(clguess)
    check("a colour name is a guess: percent, mic open", d.stage == "ask" and d.source == "colourdle" and "percent" in d.question and d.intent == "colourdle-guess")
    d = await rcl.route("what time is it")
    check("anything else carries on while the game runs", d.source != "colourdle")
    d = await rcl.route("give up")
    check("giving up reveals it with a plain answer", d.stage == "data" and d.source == "colourdle" and clsecret in d.answer)
    d = await rcl.route("Moss")
    check("game over: colour names are plain sentences again", d.source != "colourdle")
    cldry = rt.Router(None, clsess, execute=False, colourdle_url="http://colourdle:8099", now=lambda: fixed)
    d = await cldry.route("play colourdle new")
    check("dry run: would be a game, nothing started", d.source == "colourdle" and not d.handled and d.intent == "colourdle-start")
    cldown = rt.Router(hub2, ClSession(clstore, down=True), execute=True, colourdle_url="http://colourdle:8099", now=lambda: fixed)
    d = await cldown.route("play colourdle")
    check("Colourdle app down -> falls through", d.source != "colourdle")

    # who is home: a real Presence app behind a fake network, so router and presence are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "presence"))
    import presence as prs

    class PresenceHub:
        def __init__(self):
            self.sent = []

        async def command(self, ctype, **f):
            self.sent.append((ctype, f))
            return None

    phub = PresenceHub()
    (out / "presence").mkdir(exist_ok=True)
    (out / "presence" / "presence.md").write_text("## people\n- Sam: person.sam\n- Alex: person.alex\n## rooms\n- kitchen: binary_sensor.k\n")
    pstore = prs.Presence(out / "presence", phub, None, None, journal=False)
    for ent, state in (("person.sam", "home"), ("person.alex", "not_home"), ("binary_sensor.k", "on")):
        pstore.st[ent] = (state, {}, fixed.timestamp() - 600)

    class PresenceSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await pstore.say(json["text"], execute=json.get("execute", True))
            return R()

    psess = PresenceSession(pstore)
    rps = rt.Router(hub2, psess, execute=True, presence_url="http://presence:8099/", now=lambda: fixed)
    check("presence stage sits right after ask, before the hub's agent", [n for n, _ in rps.stages][:3] == ["ask", "presence", "action"])
    allp = rt.Router(hub2, psess, execute=True, inbox_url="http://inbox:8099", notes_url="http://notes:8099", timers_url="http://timers:8099",
                     scenes_url="http://scenes:8099", presence_url="http://presence:8099", now=lambda: fixed)
    check("with everything: presence follows scenes", [n for n, _ in allp.stages][:7] == ["ask", "inbox", "notes", "timers", "scenes", "presence", "action"])
    check("no presence_url -> no presence stage", "presence" not in [n for n, _ in rt.Router(hub2, psess).stages])
    hub_calls = len(hub2.sent)
    d = await rps.route("Allegra, who is home?")
    check("who is home answered by Presence, never reaches the hub's agent", d.stage == "action" and d.answer == "Only Sam is home, in the kitchen."
          and d.source == "presence" and d.intent == "presence-who" and not any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    d = await rps.route("where is Alex")
    check("where is Alex", d.source == "presence" and d.answer.startswith("Alex is away."))
    d = await rps.route("tell Alex dinner is in the oven when he gets home")
    check("message for later saved", d.source == "presence" and d.answer == "Okay, I will tell Alex when Alex gets home." and len(pstore.messages) == 1)
    hub_calls = len(hub2.sent)
    d = await rps.route("where is the remote")
    check("anything else carries on", d.source != "presence" and any(c == "conversation/process" for c, _ in hub2.sent[hub_calls:]))
    pdry = rt.Router(None, psess, execute=False, presence_url="http://presence:8099", now=lambda: fixed)
    d = await pdry.route("we have guests")
    check("dry run: would change guest mode, nothing changed", d.stage == "action" and not d.handled and d.intent == "presence-guests-on" and not pstore.guests)
    pdown = rt.Router(hub2, PresenceSession(pstore, down=True), execute=True, presence_url="http://presence:8099", now=lambda: fixed)
    d = await pdown.route("who is home")
    check("Presence app down -> falls through", d.stage in ("action", "claude") and d.source != "presence")

    # the word groups games: a real Connections app behind a fake network, so router and game are tested together
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "connections"))
    import connections as cxm
    import random as _random2

    cxstore = cxm.Connections(out / "connections", None, journal=False, rng=_random2.Random(1))
    cxstore.import_data({"topic": "words", "fact": "Rooks are birds in the crow family.",
                         "groups": [{"link": "Chess pieces", "level": 1, "items": ["Bishop", "Knight", "Pawn", "King"]},
                                    {"link": "Birds", "level": 2, "items": ["Rook", "Swift", "Wren", "Raven"]},
                                    {"link": "Construction machines", "level": 3, "items": ["Crane", "Digger", "Bulldozer", "Excavator"]},
                                    {"link": "Sound like numbers", "level": 4, "items": ["Won", "Too", "For", "Ate"]}]})
    cxstore.allow_unverified = True

    class CxSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await cxstore.say(json["text"], execute=json.get("execute", True))
            return R()

    cxsess = CxSession(cxstore)
    rcx = rt.Router(hub2, cxsess, execute=True, feedback_url="http://feedback:8099", connections_url="http://connections:8099/", now=lambda: fixed)
    check("connections stage is before everything else", [n for n, _ in rcx.stages][:3] == ["connections", "feedback", "ask"])
    cxall = rt.Router(hub2, cxsess, execute=True, trivia_url="http://t:8099", colourdle_url="http://c:8099", connections_url="http://x:8099", now=lambda: fixed)
    check("with all three games: quiz, colours, words", [n for n, _ in cxall.stages][:4] == ["trivia", "colourdle", "connections", "ask"])
    check("no connections_url -> no stage", "connections" not in [n for n, _ in rt.Router(hub2, cxsess).stages])
    d = await rcx.route("king bishop knight pawn")
    check("no game running: four words are just a sentence", d.source != "connections")
    d = await rcx.route("Allegra, play Connections")
    check("starting keeps the microphone open and reads the words", d.stage == "ask" and d.source == "connections" and "Excavator" in d.question)
    d = await rcx.route("group: king, bishop, knight, pawn")
    check("a group: answered, mic open", d.stage == "ask" and d.source == "connections" and "Yellow: Chess pieces" in d.question)
    d = await rcx.route("what time is it")
    check("anything else carries on while the game runs", d.source != "connections")
    d = await rcx.route("give up")
    check("giving up ends it with a plain answer", d.stage == "data" and d.source == "connections" and "Here they are" in d.answer)
    cxdry = rt.Router(None, cxsess, execute=False, connections_url="http://connections:8099", now=lambda: fixed)
    d = await cxdry.route("play the connecting wall")
    check("dry run: would be a game, nothing started", d.source == "connections" and not d.handled and d.intent == "wall-start")
    cxdown = rt.Router(hub2, CxSession(cxstore, down=True), execute=True, connections_url="http://connections:8099", now=lambda: fixed)
    d = await cxdown.route("play connections")
    check("Connections app down -> falls through", d.source != "connections")

    # the geography game: a real På spåret app behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pasparet"))
    import pasparet as ppm

    def _dest(name, country, capital=True):
        return {"name": name, "country": country, "capital": capital, "topic": "geography", "fact": f"{name} is worth a visit.",
                "clues": [f"Clue {i} about a place whose first letters are {name[:2].lower()}x, number {i}." for i in range(1, 6)],
                "questions": [{"q": f"Which river runs through {name}, question {i}?", "a": f"River{i}"} for i in (1, 2)]}

    ppstore = ppm.Pasparet(out / "pasparet", None, journal=False, allow_unverified=True, rng=_random2.Random(1))
    ppstore.import_data([_dest("Stockholm", "Sweden"), _dest("Vienna", "Austria"), _dest("Rome", "Italy")])

    class PpSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down is True:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await ppstore.say(json["text"], execute=json.get("execute", True))
            return R()

    ppsess = PpSession(ppstore)
    rpp = rt.Router(hub2, ppsess, execute=True, feedback_url="http://feedback:8099", pasparet_url="http://pasparet:8099/", now=lambda: fixed)
    check("pasparet stage is before everything else", [n for n, _ in rpp.stages][:3] == ["pasparet", "feedback", "ask"])
    ppall = rt.Router(hub2, ppsess, execute=True, trivia_url="http://t:8099", colourdle_url="http://c:8099", connections_url="http://x:8099",
                      pasparet_url="http://p:8099", now=lambda: fixed)
    check("with all four games: quiz, colours, geography, words",
          [n for n, _ in ppall.stages][:5] == ["trivia", "colourdle", "pasparet", "connections", "ask"])
    check("no pasparet_url -> no stage", "pasparet" not in [n for n, _ in rt.Router(hub2, ppsess).stages])
    d = await rpp.route("Vienna")
    check("no round running: a place is just a sentence", d.source != "pasparet")
    d = await rpp.route("Allegra, play På spåret")
    check("starting keeps the microphone open and reads clue 1",
          d.stage == "ask" and d.source == "pasparet" and "Destination 1 of 3" in d.question and "Clue 1, for 10 points" in d.question)
    d = await rpp.route("next clue")
    check("next clue: answered, mic open", d.stage == "ask" and d.source == "pasparet" and "Clue 2, for 8 points" in d.question)
    d = await rpp.route("what time is it")
    check("anything else carries on while the round runs", d.source != "pasparet")
    d = await rpp.route("give up")
    check("giving up ends it with a plain answer", d.stage == "data" and d.source == "pasparet" and "Total: 0 out of 36" in d.answer)
    ppdry = rt.Router(None, ppsess, execute=False, pasparet_url="http://pasparet:8099", now=lambda: fixed)
    d = await ppdry.route("play pa sparet")
    check("dry run: would be a game, nothing started", d.source == "pasparet" and not d.handled and d.intent == "pasparet-start")
    ppdown = rt.Router(hub2, PpSession(ppstore, down=True), execute=True, pasparet_url="http://pasparet:8099", now=lambda: fixed)
    d = await ppdown.route("play pa sparet")
    check("På spåret app down -> falls through", d.source != "pasparet")

    # paper lessons: a real Lessons app behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lessons"))
    import lessons as lsm

    lsstore = lsm.Lessons(out / "lessons", None, None, journal=False, rng=_random2.Random(1))
    (out / "lessons" / "lessons" / "salt").mkdir(parents=True)
    (out / "lessons" / "lessons" / "salt" / "lesson.json").write_text(json.dumps({
        "title": "Salt filters", "topic": "salt", "made": "2026-12-14", "spoken": "Sheets block salt. They clog.", "sections": [], "key_terms": [],
        "takeaways": ["Holes block salt."], "limits": [],
        "questions": [{"id": 1, "type": "choice", "question": "What do the sheets block?", "options": ["Salt", "Water"], "answer": 0,
                       "explanation": "Holes are tiny.", "evidence": "x", "page": 1},
                      {"id": 2, "type": "short", "question": "What happens after a week?", "accepts": ["clogging"], "explanation": "", "evidence": "y", "page": 2}]}))

    class LsSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await lsstore.say(json["text"], execute=json.get("execute", True))
            return R()

    lssess = LsSession(lsstore)
    rls = rt.Router(hub2, lssess, execute=True, lessons_url="http://lessons:8099/", trivia_url="http://t:8099", now=lambda: fixed)
    check("lessons stage is first, before the quiz app", [n for n, _ in rls.stages][:2] == ["lessons", "trivia"])
    check("no lessons_url -> no stage", "lessons" not in [n for n, _ in rt.Router(hub2, lssess).stages])
    d = await rls.route("what time is it")
    check("not about a paper: carries on", d.source != "lessons")
    d = await rls.route("summarise the latest paper")
    check("summary: read, mic open", d.stage == "ask" and d.source == "lessons" and "Sheets block salt" in d.question and d.question.endswith("Want a quiz on it?"))
    d = await rls.route("yes")
    check("yes starts the quiz", d.stage == "ask" and d.source == "lessons" and "Question 1." in d.question)
    d = await rls.route("A")
    check("an answer is marked and the next question asked", d.stage == "ask" and d.source == "lessons" and "Question 2." in d.question)
    d = await rls.route("clogging")
    check("last answer ends the quiz with a plain answer", d.stage == "data" and d.source == "lessons" and "You got 2 out of 2." in d.answer)
    check("quiz result is never cut short", d.intent == "lessons-quiz-end" and rt.Router(hub2, lssess, short_chars=20).brief(d.answer, d.intent, d.stage)[1] is False
          and rt.Router(hub2, lssess, short_chars=20).brief(d.answer, "other", d.stage)[1] is True)
    lsdry = rt.Router(None, lssess, execute=False, lessons_url="http://lessons:8099", now=lambda: fixed)
    d = await lsdry.route("quiz me on the paper")
    check("dry run: would start a quiz, nothing started", d.source == "lessons" and not d.handled and d.intent == "lessons-quiz-start" and lsstore.quiz is None)
    lsdown = rt.Router(hub2, LsSession(lsstore, down=True), execute=True, lessons_url="http://lessons:8099", now=lambda: fixed)
    d = await lsdown.route("quiz me on the paper")
    check("Lessons app down -> falls through", d.source != "lessons")

    # reading lists: a real Reading app behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "reading"))
    import reading as rdm

    _paper = lambda i: {"source": "arXiv", "rank": i, "arxiv": f"2501.0000{i}", "doi": "", "title": f"Salt filter membranes, part {i}", "abstract": "Membranes block salt. They clog after a week.",
                        "authors": ["Ann Lee", "Bo Chen"], "date": "2025-01-0%d" % (i + 1), "year": 2025, "venue": "", "cites": None, "influential": None,
                        "url": "https://arxiv.org/abs/x", "pdf": "https://arxiv.org/pdf/x"}

    class RdWeb:
        async def get(self, url, params=None, headers=None, as_bytes=False, limit=None):
            if as_bytes:
                return b"%PDF-fake"
            if url == rdm.ARXIV_URL:
                return rdm.ARXIV_TEST
            raise rdm.SourceError("HTTP 503")

    rdm.ARXIV_TEST = ("<feed xmlns='http://www.w3.org/2005/Atom'>" + "".join(
        f"<entry><id>http://arxiv.org/abs/2501.0000{i}v1</id><title>Salt filter membranes, part {i}</title><summary>Membranes block salt. They clog after a week.</summary>"
        f"<published>2025-01-0{i + 1}T00:00:00Z</published><author><name>Ann Lee</name></author><author><name>Bo Chen</name></author>"
        f"<link title='pdf' href='http://arxiv.org/pdf/2501.0000{i}v1'/></entry>" for i in range(4)) + "</feed>")
    (out / "lessons" / "drop").mkdir(parents=True, exist_ok=True)
    rdstore = rdm.Reading(out / "reading", RdWeb(), None, journal=False, lessons_root=out / "lessons", notes_root=None, wait=3)

    class RdSession(TimersSession):
        def post(self, url, json=None, timeout=None):
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down:
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    return await rdstore.say(json["text"], execute=json.get("execute", True))
            return R()

    rdsess = RdSession(rdstore)
    rrd = rt.Router(hub2, rdsess, execute=True, reading_url="http://reading:8099/", trivia_url="http://t:8099", now=lambda: fixed)
    check("reading stage is first, before the quiz app", [n for n, _ in rrd.stages][:2] == ["reading", "trivia"])
    check("no reading_url -> no stage", "reading" not in [n for n, _ in rt.Router(hub2, rdsess).stages])
    d = await rrd.route("what time is it")
    check("not about reading lists: carries on", d.source != "reading")
    d = await rrd.route("make a reading list on salt filter membranes")
    check("made: answer with count and the top paper, offers the top three",
          d.stage == "ask" and d.source == "reading" and "I found 4 papers" in d.question and d.question.endswith("Want to hear the top three?"))
    d = await rrd.route("yes")
    check("yes reads three, mic open", d.stage == "ask" and d.source == "reading" and d.question.count("Number ") == 3)
    d = await rrd.route("tell me about number 2")
    check("one paper read, lesson offered", d.stage == "ask" and d.source == "reading" and "Membranes block salt." in d.question and d.question.endswith("make a lesson from it?"))
    d = await rrd.route("yes")
    check("yes sends it to Lessons, plain answer", d.stage == "data" and d.source == "reading" and d.answer.startswith("Sent it to Lessons") and len(list((out / "lessons" / "drop").glob("*.pdf"))) == 1)
    check("reading answers are never cut short", rt.Router(hub2, rdsess, short_chars=20).brief("Number 1: a long title. Number 2: another. " * 4, "reading-read", "data")[1] is False)
    rdry = rt.Router(None, rdsess, execute=False, reading_url="http://reading:8099", now=lambda: fixed)
    d = await rdry.route("make a reading list on bees")
    check("dry run: would be a reading list, nothing searched", d.source == "reading" and not d.handled and d.intent == "reading-make" and len(rdstore.library()) == 1)
    rdown = rt.Router(hub2, RdSession(rdstore, down=True), execute=True, reading_url="http://reading:8099", now=lambda: fixed)
    d = await rdown.route("make a reading list on bees")
    check("Reading app down -> falls through", d.source != "reading")

    # web
    from aiohttp.test_utils import TestClient, TestServer
    rec4 = rt.Recorder(out / "web.jsonl", hub, journal="all")
    async with TestClient(TestServer(rt.make_app(r, rec4))) as c:
        resp = await c.post("/route", json={"text": "what time is it"})
        body = await resp.json()
        check("POST /route", resp.status == 200 and body["stage"] == "data" and body["answer"] == "It's 19:05.")
        check("/route says it is serving", body.get("serving") is True)
        resp = await c.post("/route", json={"text": "turn on the kitchen light", "execute": False})
        body = await resp.json()
        check("execute=false guesses without acting", body["stage"] == "action" and body["handled"] is False)
        check("a dry guess is not 'serving'", body.get("serving") is False)
        check("bad body -> 400", (await c.post("/route", data="nope")).status == 400)
        stats = await (await c.get("/api/stats")).json()
        check("stats", stats["total"] == 2)
        check("recent", len((await (await c.get("/api/recent")).text()).splitlines()) == 2)
        check("index page", (await c.get("/")).status == 200)
    rl = rt.Router(hub2, csess, execute=True, cache_url="http://cache:8099", now=lambda: fixed)
    async with TestClient(TestServer(rt.make_app(rl, rt.Recorder(out / "web2.jsonl", None)))) as c:
        body = await (await c.post("/learn", json={"text": "who wrote macbeth", "answer": "William Shakespeare."})).json()
        check("POST /learn hands the answer to the cache", body["stored"] is True and csess.calls[-1][0].endswith("/store"))
        check("POST /learn bad body -> 400", (await c.post("/learn", json={"text": "x"})).status == 400)


    # short answer first, then "Want to hear more?"
    LONG = ("The sky looks blue because air scatters short blue light more than red light. This is called Rayleigh "
            "scattering. At sunset the light travels farther, so the blue is gone and the sky turns red and orange.")

    async def longdata(router, text, norm):
        if norm == "why is the sky blue":
            return rt.Decision("search", "test", answer=LONG, intent="wikipedia", source="test")
        if norm == "what time is it long":
            return rt.Decision("data", "test", answer=LONG, intent="clock")
        if norm == "turn it on long":
            return rt.Decision("action", "test", answer=LONG)
        return None

    sr = rt.Router(hub, FakeSession(WIKI), execute=True, now=lambda: fixed, short_chars=160)
    sr.add_stage("longtest", longdata, before="action")
    d = await sr.route("why is the sky blue")
    check("short: long answer -> first sentence + offer", d.answer == "The sky looks blue because air scatters short blue "
          "light more than red light. Want to hear more?" and d.offer_more)
    d = await sr.route("yes please")
    check("short: 'yes' speaks the rest, once", d.intent == "more" and d.answer.startswith("This is called Rayleigh")
          and d.answer.endswith("orange.") and not d.offer_more)
    d = await sr.route("yes")
    check("short: the rest is spoken only once", d.intent != "more")
    await sr.route("why is the sky blue")
    d = await sr.route("no thanks")
    check("short: 'no' drops it", d.answer == "Okay." and sr.pending is None)
    await sr.route("why is the sky blue")
    d = await sr.route("what time is it")
    d2 = await sr.route("yes")
    check("short: another question drops it", d.intent == "clock" and d2.intent != "more")
    await sr.route("why is the sky blue")
    sr.clock = lambda: time.time() + 600
    d = await sr.route("go on")
    check("short: too late (2 minutes) -> not the rest", d.intent != "more")
    sr.clock = time.time
    d = await sr.route("what time is it long")
    check("short: clock/date never cut", d.answer == LONG and not d.offer_more)
    d = await sr.route("turn it on long")
    check("short: actions never cut", d.answer == LONG and not d.offer_more)
    plain = rt.Router(hub, FakeSession(WIKI), execute=True, now=lambda: fixed)
    plain.add_stage("longtest", longdata, before="action")
    d = await plain.route("why is the sky blue")
    check("short: short_chars 0 = off", d.answer == LONG and not d.offer_more)
    dry = rt.Router(None, FakeSession(WIKI), execute=False, now=lambda: fixed, short_chars=160)
    dry.add_stage("longtest", longdata, before="action")
    d = await dry.route("why is the sky blue")
    check("short: dry run / observe never cuts", d.answer == LONG and dry.pending is None)
    check("short: an answer that is short enough stays", rt.shorten("Paris is the capital of France. It is big.", 160) is None)
    check("short: Dr. and U.S. do not end a sentence", rt.split_sentences("Dr. Who is a show. It is old.") == ["Dr. Who is a show.", "It is old."])
    one = "Photosynthesis is the process by which green plants turn light, water and carbon dioxide into sugar and oxygen, which they use to grow and which the rest of life breathes, and that is why forests and fields matter so much to the air."
    f, rest = rt.shorten(one, 100)
    check("short: one long sentence is cut at a comma", f.endswith(".") and len(f) < len(one) and rest)
    check("short: one long sentence with no break stays", rt.shorten("word " * 80, 100) is None)

    sj = FakeHub()
    srv = rt.Router(sj, FakeSession(WIKI), execute=True, now=lambda: fixed, short_chars=160)
    async with TestClient(TestServer(rt.make_app(srv, rt.Recorder(out / "web3.jsonl", sj, journal="all")))) as c:
        body = await (await c.post("/brief", json={"text": "why is the sky blue", "answer": LONG})).json()
        check("POST /brief cuts a long answer", body["offer_more"] is True and body["answer"].endswith("Want to hear more?")
              and body["serving"] is True)
        check("...and the journal hears about it", any("short answer first" in str(f) for _, f in sj.sent))
        body = await (await c.post("/route", json={"text": "yes"})).json()
        check("...then 'yes' on /route speaks the rest", body.get("intent") == "more" and "Rayleigh" in body["answer"])
        body = await (await c.post("/brief", json={"text": "x", "answer": "Short."})).json()
        check("POST /brief leaves a short answer", body["offer_more"] is False and body["answer"] == "Short.")
        check("POST /brief bad body -> 400", (await c.post("/brief", json={"text": "x"})).status == 400)

    # source validator: a real Validator and a real Cache behind a fake network
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "validator"))
    import validator as vd

    class ValSession(CacheSession):
        def __init__(self, cache, validator, payload=None, down=False):
            super().__init__(cache, payload, down)
            self.validator = validator

        def post(self, url, json=None, timeout=None):
            if "validator" not in url:
                return super().post(url, json=json, timeout=timeout)
            sess = self
            sess.calls.append((url, json))

            class R:
                status = 200

                async def __aenter__(s):
                    if sess.down == "validator":
                        raise rt.aiohttp.ClientConnectionError("down")
                    return s

                async def __aexit__(s, *a):
                    return False

                async def json(s, content_type=None):
                    if url.endswith("/say"):
                        return sess.validator.say(json["text"], execute=json.get("execute", True))
                    return await sess.validator.validate(json["text"], json["answer"], json.get("source", ""),
                                                         search_json=json.get("search"), gather=json.get("gather", True))
            return R()

    AGREE = {"results": [
        {"url": "https://en.wikipedia.org/wiki/Canberra", "title": "Canberra", "content": "Canberra is the capital city of Australia. Founded following the federation of the colonies in 1901, it is located in the Australian Capital Territory."},
        {"url": "https://www.britannica.com/place/Canberra", "title": "Canberra", "content": "Canberra, capital of Australia, is the seat of the national government."}]}
    EVEREST = {"results": [
        {"url": "https://en.wikipedia.org/wiki/Everest", "title": "Everest", "content": "Mount Everest is 8,849 metres high, the highest mountain on Earth above sea level."},
        {"url": "https://www.britannica.com/e", "title": "Everest", "content": "Mount Everest is 8,611 metres high according to an old survey of the mountain range."}]}
    vcache = ch.AnswerCache(out / "vcache.db", None, clock=lambda: 1_800_000_000.0)
    val = vd.Validator(out / "val", None, search=None)
    vsess = ValSession(vcache, val, AGREE)
    rv = rt.Router(hub2, vsess, execute=True, search_url="http://s", cache_url="http://cache:8099",
                   validator_url="http://2cc80adb-validator:8099/", now=lambda: fixed)
    check("validator: `sure` stage sits right after ask", [n for n, _ in rv.stages][:2] == ["ask", "sure"] or "sure" in [n for n, _ in rv.stages])
    check("validator: no validator_url -> no sure stage", "sure" not in [n for n, _ in rt.Router(hub2, vsess).stages])
    d = await rv.route("What is the capital of Australia?")
    check("validator: confirmed answer is spoken plainly with its score",
          d.stage == "search" and d.answer.startswith("Canberra is the capital") and d.confidence and d.confidence >= 75
          and "confirmed" in d.reason and "confidence" in d.public())
    check("validator: ...and remembered", vcache.stats()["entries"] == 1)
    d = await rv.route("how sure are you")
    check("validator: 'how sure are you' answers from the last check", d.stage == "data" and d.intent == "how-sure" and "percent" in d.answer)
    check("validator: 'how sure' is never cut short", rv.pending is None)
    d = await rv.route("are you sure")
    check("validator: 'are you sure' too", d.intent == "how-sure")
    check("validator: ordinary sentences never reach the validator's /say",
          not any(u.endswith("/say") and "capital" in str(j) for u, j in vsess.calls))

    vsess.payload = EVEREST
    d = await rv.route("How high is Mount Everest?")
    check("validator: sources disagree -> not said as fact, goes to Claude, not remembered",
          d.stage == "claude" and not d.handled and d.intent == "doubted-fact" and vcache.stats()["entries"] == 1)
    check("validator: ...and the reason says why", "%" in d.reason and "says something different" in d.reason)
    d = await rv.route("how sure are you")
    check("validator: 'how sure' after a doubted answer", d.answer.startswith("Not very"))

    vsess.payload = {"results": [{"url": "https://en.wikipedia.org/wiki/Canberra", "title": "Canberra", "content": "Canberra is the capital city of Australia, located in the Australian Capital Territory."},
                                 {"url": "https://www.reddit.com/r/x", "title": "x", "content": "People say the capital of Australia is Sydney but it is Canberra honestly for sure."}]}
    val.unchecked = "hedge"
    val2 = vd.Validator(out / "val2", None, unchecked="hedge")
    rv2 = rt.Router(hub2, ValSession(vcache, val2, vsess.payload), execute=True, search_url="http://s", cache_url="http://cache:8099",
                    validator_url="http://2cc80adb-validator:8099", now=lambda: fixed, short_chars=400)
    d = await rv2.route("what is the capital of australia city")
    check("validator: only one source says anything -> unchecked; hedge setting adds the warning",
          d.stage == "search" and d.answer.startswith(vd.HEDGE["unchecked"]))

    # validator down / not answering: exactly as before
    rd2 = rt.Router(hub2, ValSession(ch.AnswerCache(out / "vcache2.db", None, clock=lambda: 1_800_000_000.0), val, AGREE, down="validator"),
                    execute=True, search_url="http://s", cache_url="http://cache:8099",
                    validator_url="http://2cc80adb-validator:8099", now=lambda: fixed)
    d = await rd2.route("What is the capital of Australia?")
    check("validator down: answered and remembered as before", d.stage == "search" and d.confidence is None
          and d.answer.startswith("Canberra is the capital") and rd2.session.cache.stats()["entries"] == 1)
    check("validator down: 'how sure are you' carries on to the next stage", (await rd2.route("how sure are you")).intent != "how-sure")

    # Claude's answers: /learn checks them first, in the background
    EV2 = {"results": [EVEREST["results"][0], {"url": "https://www.nationalgeographic.com/e", "title": "Everest",
                        "content": "Mount Everest is 29,032 feet high, the highest mountain on Earth above sea level."}]}

    async def validator_search(q):
        return EV2
    lval = vd.Validator(out / "val3", None, search=validator_search)
    lsess = ValSession(ch.AnswerCache(out / "vcache3.db", None, clock=lambda: 1_800_000_000.0), lval, EV2)
    lr = rt.Router(FakeHub(), lsess, execute=True, cache_url="http://cache:8099", validator_url="http://2cc80adb-validator:8099",
                   now=lambda: fixed)
    async with TestClient(TestServer(rt.make_app(lr, rt.Recorder(out / "val4.jsonl", None)))) as c:
        body = await (await c.post("/learn", json={"text": "how high is mount everest", "answer": "8,611 metres.", "source": "Claude"})).json()
        check("validator: /learn does not wait for the check", body["stored"] is False and "validator" in body["reason"])
        await asyncio.gather(*list(lr.background))
        check("validator: a Claude answer the sources contradict is not remembered", lsess.cache.stats()["entries"] == 0)
        await c.post("/learn", json={"text": "how high is mount everest", "answer": "It is 8,849 metres.", "source": "Claude"})
        await asyncio.gather(*list(lr.background))
        check("validator: one they back up is", lsess.cache.stats()["entries"] == 1)
    res = await lr.remember_checked("how high is mount everest", "8,611 metres.", "Claude")
    check("validator: remember_checked says why not", res["stored"] is False and "doubts" in res["reason"])

    pdir = Path(tempfile.mkdtemp())
    prec = rt.Recorder(pdir / "decisions.jsonl")
    await prec.record(rt.Decision("claude", "x", text="note that the gift is in the wardrobe"), "observe")
    check("a private sentence is never written", not prec.path.exists() and not prec.counts)
    print(f"\n{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)


asyncio.run(main())
