"""Journal tests: local runs, Claude's tool calls and allegra_journal events become lines; read-only tools, questions
and old history are skipped; the sensor holds the last lines; the file is trimmed. Run: python tests/test_journal.py"""
import asyncio
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "journal"))
import journal as jn  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


def ts(offset=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


class FakePub:
    def __init__(self):
        self.calls = []

    async def set(self, state, attributes):
        self.calls.append((state, attributes))


def run_events(words, local, response_type, speech="", success=(), failed=(), offset=0):
    return [
        {"type": "run-start", "timestamp": ts(offset)},
        {"type": "stt-end", "data": {"stt_output": {"text": words}}, "timestamp": ts(offset + 1)},
        {"type": "intent-start", "data": {"intent_input": words}, "timestamp": ts(offset + 1)},
        {"type": "intent-end", "timestamp": ts(offset + 1.2), "data": {"processed_locally": local, "intent_output": {
            "conversation_id": "c", "response": {
                "response_type": response_type, "speech": {"plain": {"speech": speech}},
                "data": {"success": [{"name": n, "type": "entity", "id": "light.x"} for n in success],
                         "failed": [{"name": n} for n in failed]}}}}},
    ]


class FakeHub:
    def __init__(self, runs):
        self.runs = runs   # run_id -> events

    async def command(self, ctype, handler=None, **fields):
        if ctype == "assist_pipeline/pipeline/list":
            return {"pipelines": [{"id": "p1"}]}
        if ctype == "assist_pipeline/pipeline_debug/list":
            return {"pipeline_runs": [{"pipeline_run_id": r, "timestamp": ts()} for r in self.runs]}
        if ctype == "assist_pipeline/pipeline_debug/get":
            return {"events": self.runs[fields["pipeline_run_id"]]}
        return None


async def main():
    folder = Path(tempfile.mkdtemp())
    path = folder / "allegra-journal" / "journal.txt"

    # --- pieces ------------------------------------------------------------------
    check("clean makes one line without bars", jn.clean("a |b\n c") == "a /b c")
    check("clean shortens", len(jn.clean("x" * 500)) == 160)
    check("outcome lists done and failed", jn.outcome({"response_type": "action_done", "data": {
        "success": [{"name": "Kitchen"}], "failed": [{"name": "Hall"}]}}) == "done: Kitchen; FAILED: Hall")
    check("outcome shows an error", jn.outcome({"error": "HomeAssistantError", "error_text": "no such area"})
          == "error: no such area")
    check("describe_call", jn.describe_call("HassTurnOn", {"name": "Lamp"}, {"data": {"success": [{"name": "Lamp"}]}})
          == "HassTurnOn name=Lamp -> done: Lamp")
    check("local run that changed something is an action",
          jn.local_action(run_events("turn on the kitchen light", True, "action_done", "Turned on the light",
                                     ["Kitchen light"]))[1:]
          == ("Turned on the light -> done: Kitchen light", 'heard "turn on the kitchen light"'))
    check("local question is not an action",
          jn.local_action(run_events("what time is it", True, "query_answer", "It is 7")) is None)
    check("Claude run is not a local action",
          jn.local_action(run_events("make it cosy", False, "action_done", "Done")) is None)
    check("unfinished run is not an action", jn.local_action(run_events("x", True, "action_done")[:3]) is None)

    # --- local runs through the watcher ---------------------------------------------
    pub = FakePub()
    journal = jn.Journal(path, pub, recent=10, keep_lines=5000)
    hub = FakeHub({
        "r1": run_events("turn on the kitchen light", True, "action_done", "Turned on the light", ["Kitchen light"]),
        "r2": run_events("what time is it", True, "query_answer", "It is seven"),
        "r3": run_events("old one", True, "action_done", "Turned off", ["Hall"], offset=-3600),
    })
    w = jn.Watcher(hub, journal, satellites=["assist_satellite.x"])
    w.claude_ids = {"conversation.claude"}
    await w.read_runs()
    await w.read_runs()   # read twice: no doubles
    lines = path.read_text().splitlines()
    check("one local line, written once", len(lines) == 1 and "| local | Turned on the light -> done: Kitchen light" in lines[0])
    check("a run from before the app started is skipped", not any("Hall" in l for l in lines))
    check("sensor has the line", pub.calls and "Kitchen light" in pub.calls[-1][1]["recent"])

    # --- Claude's tool calls -------------------------------------------------------------
    for c in [{"role": "user", "content": "make the bedroom cosy", "created": ts(0)},
              {"role": "assistant", "agent_id": "conversation.claude", "created": ts(1), "tool_calls": [
                  {"id": "t0", "tool_name": "GetLiveContext", "tool_args": {}},
                  {"id": "t1", "tool_name": "HassLightSet", "tool_args": {"area": "Bedroom", "brightness": 40}}]},
              {"role": "tool_result", "tool_call_id": "t0", "tool_name": "GetLiveContext", "created": ts(2),
               "tool_result": {"result": "lots of states"}},
              {"role": "tool_result", "tool_call_id": "t1", "tool_name": "HassLightSet", "created": ts(2),
               "tool_result": {"response_type": "action_done", "data": {"success": [{"name": "Bedroom lamp"}]}}},
              {"role": "assistant", "agent_id": "conversation.claude", "created": ts(3), "content": "Done, it's cosy."}]:
        await w.add("conv1", c)
    # same content again (a re-subscribe replays it): no doubles
    await w.add("conv1", {"role": "tool_result", "tool_call_id": "t1", "tool_name": "HassLightSet", "created": ts(2),
                          "tool_result": {}})
    lines = path.read_text().splitlines()
    check("Claude's action is a line", len(lines) == 2 and
          "| claude | HassLightSet area=Bedroom, brightness=40 -> done: Bedroom lamp | asked \"make the bedroom cosy\"" in lines[1])
    check("read-only tool is skipped", not any("GetLiveContext" in l for l in lines))

    # a result without an id pairs with the waiting call of the same tool
    await w.add("conv2", {"role": "user", "content": "add milk", "created": ts(4)})
    await w.add("conv2", {"role": "assistant", "agent_id": "conversation.claude", "created": ts(5),
                          "tool_calls": [{"tool_name": "HassListAddItem", "tool_args": {"item": "milk"}}]})
    await w.add("conv2", {"role": "tool_result", "tool_name": "HassListAddItem", "created": ts(6),
                          "tool_result": {"response_type": "action_done"}})
    check("result without id still pairs", "HassListAddItem item=milk | asked \"add milk\"" in path.read_text())

    # another agent's tool calls (not Claude) and Claude history from before the start are not recorded here
    await w.add("conv3", {"role": "user", "content": "x", "created": ts(-7200)})
    await w.add("conv3", {"role": "assistant", "agent_id": "conversation.claude", "created": ts(-7200),
                          "tool_calls": [{"id": "a", "tool_name": "HassTurnOff", "tool_args": {"name": "Old"}}]})
    await w.add("conv3", {"role": "tool_result", "tool_call_id": "a", "created": ts(-7199), "tool_result": {}})
    await w.add("conv4", {"role": "assistant", "agent_id": "conversation.other", "created": ts(7),
                          "tool_calls": [{"id": "b", "tool_name": "HassTurnOff", "tool_args": {"name": "Other"}}]})
    await w.add("conv4", {"role": "tool_result", "tool_call_id": "b", "created": ts(8), "tool_result": {}})
    text = path.read_text()
    check("old history and other agents are skipped", "Old" not in text and "Other" not in text)

    # --- every request and reply goes to the analysis store ------------------------------------------
    arch = jn.Archive(folder / "allegra-journal" / "conversations.jsonl", max_bytes=600)
    pub2 = FakePub()
    j2 = jn.Journal(folder / "j2" / "journal.txt", pub2, recent=20, recent_chars=3000)
    hub2 = FakeHub({
        "a1": run_events("turn on the kitchen light", True, "action_done", "Turned on the light", ["Kitchen light"]),
        "a2": run_events("what time is it", True, "query_answer", "It is seven"),
        "a3": run_events("tell me about owls", False, "action_done", "Owls hunt at night."),
        "a4": run_events("turn on the hall light", True, "error", "Sorry, no such light"),
        "a5": run_events("turn on the lamp", True, "action_done", "Done", [], ["Lamp"]),
        "a6": run_events("take a note that the gift is in the wardrobe", True, "action_done", "Noted"),
        "a7": run_events("", True, "query_answer", ""),
    })
    w2 = jn.Watcher(hub2, j2, archive=arch)
    await w2.read_runs()
    await w2.read_runs()
    rows = list(arch.rows())
    check("every request is stored once, pings are not", len(rows) == 6)
    by = {r["words"]: r for r in rows}
    check("path and reply are stored", by["tell me about owls"]["path"] == "claude"
          and by["tell me about owls"]["reply"] == "Owls hunt at night." and by["what time is it"]["path"] == "local")
    check("failures are marked", not by["turn on the hall light"]["ok"] and not by["turn on the lamp"]["ok"]
          and by["turn on the lamp"]["what"].startswith("FAILED"))
    check("private words are not stored", "[private, not stored]" in [r["words"] for r in rows])
    text = j2.path.read_text()
    check("her window has actions, Claude's replies and failures",
          "| local | Turned on the light" in text and "| claude | said: Owls hunt at night." in text
          and "FAILED" in text and "no such light" in text)
    check("read-only lookups stay out of her window", "It is seven" not in text)
    check("nothing private in her window", "wardrobe" not in text)
    j3 = jn.Journal(folder / "j3" / "journal.txt", FakePub())
    await jn.Watcher(FakeHub({}), j3, archive=jn.Archive(folder / "j3" / "c.jsonl")).log_run(
        run_events("what time is it", True, "query_answer", "It is seven"))
    check("last_said holds even a lookup", "It is seven" in j3.last_said and not j3.path.exists())
    await j2.publish()
    check("last_said is on the sensor", "last_said" in pub2.calls[-1][1])
    # rotation: small cap keeps at most two files
    for i in range(30):
        arch.add({"at": time.time(), "via": "text", "path": "local", "engine": "", "words": f"w{i}" + "x" * 50,
                  "reply": "r", "type": "query_answer", "ok": True, "what": "", "ms": 1})
    check("archive rotates and stays bounded", arch.old.exists()
          and arch.path.stat().st_size < 1200 and arch.old.stat().st_size < 1200)
    # look back
    jn.search(arch, None, "owls")   # may have rotated away; no crash
    arch2 = jn.Archive(folder / "ar2" / "conversations.jsonl")
    for words, reply in (("tell me about owls", "Owls hunt at night."), ("lights off", "Done"), ("owl facts", "Owls turn heads")):
        arch2.add({"at": time.time() - 7200, "via": "text", "path": "claude", "engine": "", "words": words,
                   "reply": reply, "type": "query_answer", "ok": True, "what": "", "ms": 1})
    check("look-back finds by all words", len(jn.search(arch2, None, "owls hunt")) == 1)
    check("look-back honours hours", jn.search(arch2, None, "owls", hours=1) == [] and len(jn.search(arch2, None, "owls", hours=3)) == 2)
    check("look-back with no query gives the newest", len(jn.search(arch2, None, "", limit=2)) == 2)
    # time ranges, partial words, and the journal's non-reply lines
    day = datetime.now().astimezone()
    arch3 = jn.Archive(folder / "ar3" / "conversations.jsonl")
    for hrs, words, reply in ((30, "turn on the lamp", "Done"), (3, "what is a fox", "A fox is a small wild dog"),
                              (1.5, "turn off the lamp", "Done"), (0.2, "who are you", "I am Allegra")):
        arch3.add({"at": time.time() - hrs * 3600, "via": "voice", "path": "claude", "engine": "", "words": words,
                   "reply": reply, "type": "query_answer", "ok": True, "what": "", "ms": 1})
    jp = folder / "ar3" / "journal.txt"
    jp.write_text(jn.make_line(time.time() - 1.9 * 3600, "claude", "HassLightSet name=Hall -> done: Hall light",
                               'asked "hall on"') + "\n"
                  + jn.make_line(time.time() - 600, "local", "Turned on the light", 'heard "x"') + "\n")
    check("time: last 2 hours", len(jn.search(arch3, jp, "", hours=2)) == 3)   # lamp off, who are you, Claude's tool call
    check("time: a range yesterday-ish", len(jn.search(arch3, jp, "lamp", since=(day - timedelta(hours=40)).strftime("%Y-%m-%d %H:%M"),
                                                      until=(day - timedelta(hours=20)).strftime("%Y-%m-%d %H:%M"))) == 1)
    check("words and time together", [h.split(" | ")[2] for h in jn.search(arch3, jp, "lamp", hours=2)] == ['heard "turn off the lamp"'])
    check("partial words fall back to the best match", "fox" in jn.search(arch3, jp, "fox zebra")[0])
    check("journal tool-call lines are searchable", any("HassLightSet" in h for h in jn.search(arch3, jp, "hall")))
    check("answers are in the result", any('said "A fox is a small wild dog"' in h for h in jn.search(arch3, jp, "fox")))
    check("local journal lines are not doubled", not any("Turned on the light" in h for h in jn.search(arch3, jp, "light")))
    ls = FakePub()
    w3 = jn.Watcher(hub2, j2, archive=arch2, lookup_pub=ls)
    await w3.on_lookup({"data": {"query": "owls", "hours": 5}})
    check("lookup event answers on its sensor", "Owls" in ls.calls[-1][1]["result"])
    await w3.on_lookup({"data": {"query": "zebra"}})
    check("lookup with no match says so", ls.calls[-1][1]["result"] == "nothing found")
    # prefixed tool names are read-only too
    w4 = jn.Watcher(hub2, j2, archive=arch2)
    w4.claude_ids = {"conversation.claude"}
    await w4.add("c9", {"role": "user", "content": "x", "created": ts(0)})
    await w4.add("c9", {"role": "assistant", "agent_id": "conversation.claude", "created": ts(1),
                        "tool_calls": [{"id": "g", "tool_name": "llm__GetDateTime", "tool_args": {}},
                                       {"id": "h", "tool_name": "homeassistant__GetLiveContext", "tool_args": {}}]})
    await w4.add("c9", {"role": "tool_result", "tool_call_id": "g", "created": ts(2), "tool_result": {}})
    await w4.add("c9", {"role": "tool_result", "tool_call_id": "h", "created": ts(2), "tool_result": {}})
    check("prefixed read-only tools are skipped", "GetDateTime" not in j2.path.read_text()
          and "GetLiveContext" not in j2.path.read_text())
    # window is capped by characters
    capj = jn.Journal(folder / "cap" / "journal.txt", FakePub(), recent=50, recent_chars=500)
    for i in range(40):
        await capj.record("claude", f"said: answer number {i} " + "y" * 40, 'heard "q"')
    check("window never exceeds its character cap", len("\n".join(capj.window())) <= 560 and capj.window()[-1].find("number 39") > 0)

    # --- the allegra_journal event --------------------------------------------------------
    await w.on_event({"data": {"by": "routine", "what": "Good night: lights off", "why": 'you said "good night"'},
                      "time_fired": ts(9)})
    await w.on_event({"data": {"why": "no what"}})
    lines = path.read_text().splitlines()
    check("event becomes a line", lines[-1].endswith('| routine | Good night: lights off | you said "good night"'))
    check("event without what is ignored", len(lines) == 4)

    # --- sensor holds the last N, oldest first ------------------------------------------------
    small = jn.Journal(folder / "s" / "journal.txt", FakePub(), recent=3, keep_lines=100)
    for i in range(5):
        await small.record("local", f"action {i}", "why", time.time() + i)
    recent = small.pub.calls[-1][1]["recent"].splitlines()
    check("sensor keeps the last 3, oldest first", [l.split(" | ")[2] for l in recent] == ["action 2", "action 3", "action 4"])
    check("sensor state is the time of the last line", small.pub.calls[-1][0] == recent[-1][:19])

    # --- a restart reads the tail back -----------------------------------------------------------
    again = jn.Journal(folder / "s" / "journal.txt", FakePub(), recent=3, keep_lines=100)
    await again.publish()
    check("restart publishes the same last lines", again.pub.calls[-1][1]["recent"].splitlines() == recent)
    empty = jn.Journal(folder / "none" / "journal.txt", FakePub())
    await empty.publish()
    check("empty journal says so", empty.pub.calls[-1][0] == "empty" and empty.pub.calls[-1][1]["recent"] == "nothing yet")

    # --- trimming ------------------------------------------------------------------------------------
    big = jn.Journal(folder / "b" / "journal.txt", FakePub(), recent=10, keep_lines=100)
    for i in range(120):
        await big.record("local", f"a{i}", "", time.time())
    kept = (folder / "b" / "journal.txt").read_text().splitlines()
    check("file is trimmed to the newest lines", len(kept) <= 111 and kept[-1].split(" | ")[2] == "a119")

    # --- private phrases -----------------------------------------------------------------------------
    priv = jn.Journal(folder / "c" / "journal.txt", FakePub())
    await priv.record("local", "Saved", 'heard "Note that the gift is in the wardrobe"')
    await priv.record("notes", "Added a note: secret", "make a note secret")
    check("private lines are never written or published", not priv.path.exists() and not priv.pub.calls)
    await priv.record("local", "Done", 'heard "footnote thatched"')
    check("a phrase inside other words is not private", len(priv.path.read_text().splitlines()) == 1)

    print(f"\n{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)


asyncio.run(main())
