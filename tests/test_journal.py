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
    check("empty journal says so", empty.pub.calls[-1] == ("empty", {"recent": "nothing yet", "lines": 0}))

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
