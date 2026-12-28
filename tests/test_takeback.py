"""Take back: sentences, undo, stop everything and good/wrong, with a made-up hub. Run: python tests/test_takeback.py"""
import asyncio
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "takeback"))
import app       # noqa: E402
import voice     # noqa: E402

NOW = [datetime(2026, 12, 28, 19, 0).timestamp()]
bad = 0


def check(name, got, want):
    global bad
    if got != want:
        bad += 1
        print("FAIL", name, "\n   got ", got, "\n   want", want)


for text, kind in {
    "Undo.": "undo", "Allegra, undo that": "undo", "Can you take that back?": "undo",
    "undo what you just did": "undo", "Yes, undo it.": "undo_yes", "Stop everything!": "stop_all",
    "Allegra, stop everything.": "stop_all", "yes cancel them": "stop_yes", "Good.": "good", "that was good": "good",
    "That was wrong.": "wrong", "wrong": "wrong", "no, that's not what I said": "wrong",
    "stop": "", "stop the music": "", "good morning": "", "turn off the lights": "", "cancel the alarm": "",
    "what is wrong with my sleep": "", "yes remove it": "",
    "cancel all timers": "timers_all", "stop all of my timers": "timers_all", "cancel my timers": "timers_all",
    "cancel the timer": "", "cancel all alarms": "", "cancel timers": "",
    "turn on undo test": "", "add undo tape to the shopping list": "",
    "could you please undo the last change": "undo",
}.items():
    check(text, app.kind_of(text), kind)

NAMES = {"light.main": "Main room ceiling lamps", "light.kitchen": "Kitchen ceiling lamp",
         "light.living": "Living room ceiling lamp", "media_player.voice": "Voice", "fan.air": "Air purifier"}
GROUPS = {"light.main": ["light.kitchen", "light.living"]}


class FakeHub:
    def __init__(self):
        self.the_runs, self.calls, self.lists, self.said = [], [], {}, []
        self.the_states, self.the_timers, self.the_native = {}, set(), []

    async def runs(self): return self.the_runs
    async def targets(self): return NAMES, GROUPS
    async def states(self): return self.the_states
    async def call(self, *c): self.calls.append(c)
    async def items(self, e): return self.lists.get(e, [])
    async def running(self): return self.the_timers
    async def say_timer(self, t): self.said.append(t)
    async def native_timers(self): return self.the_native
    async def calendar_remove(self): return "Remove Dentist on Friday? Say: Allegra, yes remove it."


def run(words, reply="Done.", ago=30, voice_=True, path="local"):
    t = NOW[0] - ago
    return {"words": words, "reply": reply, "path": path, "type": "action_done", "start": t, "end": t + 2,
            "voice": voice_}


def make():
    hub = FakeHub()
    memory = app.Memory(now=lambda: NOW[0])
    feedback = app.Feedback(Path(tempfile.mkdtemp()) / "feedback.jsonl", max_bytes=600)
    return hub, memory, app.Takeback(hub, memory, feedback, now=lambda: NOW[0])


def change(memory, entity, old, new, ago=29, attrs_old=None, attrs_new=None, user=None):
    keep = NOW[0]
    NOW[0] = keep - ago
    memory.state_changed({"entity_id": entity, "old_state": {"state": old, "attributes": attrs_old or {}},
                          "new_state": {"state": new, "attributes": attrs_new or {}}}, {"user_id": user})
    NOW[0] = keep


async def main():
    ask = lambda t, text: t.answer(text)

    # lights: the group is named once, the bulbs are what gets put back, brightness too
    hub, memory, t = make()
    hub.the_runs = [run("turn off the lights"), run("undo", ago=1)]
    warm = {"brightness": 120, "color_mode": "color_temp", "color_temp_kelvin": 2700}
    for e in ("light.kitchen", "light.living", "light.main"):
        change(memory, e, "on", "off", attrs_old=warm)
    change(memory, "light.led_ring", "off", "on")          # not exposed: her own light ring
    check("ask", await ask(t, "undo"),
          "Undo turning off the Main room ceiling lamps? Say: Allegra, yes undo it.")
    check("nothing before yes", hub.calls, [])
    check("yes", await ask(t, "yes undo it"), "Undone: turning off the Main room ceiling lamps.")
    check("calls", hub.calls, [("light", "turn_on", {"entity_id": e, "brightness": 120, "color_temp_kelvin": 2700})
                               for e in ("light.kitchen", "light.living")])
    check("only once", await ask(t, "yes undo it"), "There is nothing waiting to be undone.")
    check("not offered again", (await ask(t, "undo")).startswith("I haven't"), True)
    t.undone.clear()

    # yes too late, or after something else
    await ask(t, "undo")
    NOW[0] += 200
    check("late", await ask(t, "yes undo it"), "There is nothing waiting to be undone.")
    NOW[0] -= 200

    # a tap in the phone app during a spoken request is not hers; old changes are out of reach
    hub, memory, t = make()
    hub.the_runs = [run("what time is it")]
    change(memory, "light.kitchen", "off", "on", user="someone")
    check("tap", await ask(t, "undo"), "I haven't changed anything in the last ten minutes that I can undo.")
    hub.the_runs = [run("turn on the kitchen light", ago=900)]
    change(memory, "light.kitchen", "off", "on", ago=899)
    check("old", (await ask(t, "undo")).startswith("I haven't"), True)

    # a question after the action: undo still reaches the action
    hub, memory, t = make()
    hub.the_runs = [run("turn on the kitchen light", ago=120), run("what is the weather", ago=20)]
    change(memory, "light.kitchen", "off", "on", ago=119)
    check("past a question", await ask(t, "undo"),
          "Undo turning on the Kitchen ceiling lamp? Say: Allegra, yes undo it.")

    # the speaker changing state when she talks is not music
    hub, memory, t = make()
    hub.the_runs = [run("turn on the kitchen light")]
    change(memory, "light.kitchen", "off", "on")
    change(memory, "media_player.voice", "idle", "playing")
    check("tts", await ask(t, "undo"), "Undo turning on the Kitchen ceiling lamp? Say: Allegra, yes undo it.")
    hub.the_runs = [run("play some jazz", "Playing jazz.")]
    check("music", await ask(t, "undo"), "Undo turning on the Kitchen ceiling lamp and playing music on the Voice? "
          "Say: Allegra, yes undo it.")

    # a reminder and a timer
    hub, memory, t = make()
    memory.list_items("todo.reminders", [])
    NOW[0] -= 29
    memory.list_items("todo.reminders", [{"uid": "u1", "summary": "call mum", "due": "2026-12-29T09:00:00",
                                          "status": "needs_action"}])
    memory.running_timers(set())
    memory.running_timers({"quick"})
    NOW[0] += 29
    hub.the_runs = [run("remind me to call mum tomorrow")]
    check("reminder", await ask(t, "undo"), "Undo the reminder to call mum at 9:00 tomorrow and starting the quick "
          "timer? Say: Allegra, yes undo it.")
    await ask(t, "yes undo it")
    check("reminder gone", hub.calls, [("todo", "remove_item", {"entity_id": "todo.reminders", "item": "u1"})])
    check("timer gone", hub.said, ["cancel the quick timer"])

    # something taken off a list comes back
    hub, memory, t = make()
    memory.list_items("todo.shopping_list", [{"uid": "m", "summary": "milk", "status": "needs_action"}])
    NOW[0] -= 29
    memory.list_items("todo.shopping_list", [])
    NOW[0] += 29
    hub.the_runs = [run("remove milk")]
    check("removed", await ask(t, "undo"), "Undo removing milk from the shopping list? Say: Allegra, yes undo it.")
    await ask(t, "yes undo it")
    check("added back", hub.calls, [("todo", "add_item", {"entity_id": "todo.shopping_list", "item": "milk"})])

    # calendar goes to the Calendar app
    hub.the_runs = [run("add dentist to the calendar", "Added Dentist, on Friday, to the shared calendar.", ago=20)]
    check("calendar", (await ask(t, "undo")).startswith("Remove Dentist"), True)

    # stop everything
    hub, memory, t = make()
    check("nothing", await ask(t, "stop everything"), "Nothing was ringing or playing.")
    hub.the_states = {"input_boolean.alarm_ringing": {"state": "on"}, "media_player.voice": {"state": "playing"},
                      "light.kitchen": {"state": "on"}}
    hub.lists = {"todo.alarms": [{"uid": "w", "summary": "Wake-up", "due": "2026-12-29T07:00:00"},
                                 {"uid": "t", "summary": "Timer 5 minutes", "due": "2026-12-28T19:05:00"}],
                 "todo.reminders": [{"uid": "r", "summary": "call mum"}]}
    hub.the_timers = {"pasta"}
    check("stop", await ask(t, "stop everything"),
          "Stopped the ringing and what was playing. Still set: a wake-up at 7:00 tomorrow, 2 timers and one reminder. "
          "Cancel those too? Say: Allegra, yes cancel them.")
    check("only stops", [c[1] for c in hub.calls], ["turn_off", "media_pause"])
    check("nothing cancelled yet", hub.said, [])
    hub.calls.clear()
    check("cancel", await ask(t, "yes cancel them"), "Cancelled.")
    check("cancelled", ([c[2]["item"] for c in hub.calls], hub.said),
          (["w", "t", "r"], ["cancel the pasta timer"]))
    await ask(t, "stop everything")
    await ask(t, "good")
    check("moved on", await ask(t, "yes cancel them"), "There is nothing waiting to be cancelled.")

    # every timer, wherever it lives
    hub, memory, t = make()
    check("no timers", await ask(t, "cancel all timers"), "There are no timers running.")
    hub.lists = {"todo.alarms": [{"uid": "t", "summary": "Timer 5 minutes"}, {"uid": "w", "summary": "Wake-up"}]}
    hub.the_timers, hub.the_native = {"quick"}, [("eggs", "timer_list.voice", "n1")]
    check("all timers", await ask(t, "cancel all timers"), "Cancelled 3 timers.")
    check("where", (hub.calls, hub.said), ([("todo", "remove_item", {"entity_id": "todo.alarms", "item": "t"}),
          ("timer_list", "cancel_timer", {"entity_id": "timer_list.voice", "timer_id": "n1"})],
          ["cancel the quick timer"]))

    # undoing one of the speaker's own timers
    hub, memory, t = make()
    memory.running_timers(set())
    NOW[0] -= 29
    memory.running_timers({("", "timer_list.voice", "n2")})
    NOW[0] += 29
    hub.the_runs = [run("set a timer for five minutes")]
    check("native undo", await ask(t, "undo"), "Undo starting the timer? Say: Allegra, yes undo it.")
    await ask(t, "yes undo it")
    check("native gone", hub.calls, [("timer_list", "cancel_timer", {"entity_id": "timer_list.voice", "timer_id": "n2"})])

    # good / wrong
    hub, memory, t = make()
    check("nothing to rate", await ask(t, "wrong"), "There is nothing recent to rate.")
    hub.the_runs = [run("how tall is Everest", "8,849 metres.", ago=40, path="claude"), run("wrong", ago=2)]
    check("wrong", await ask(t, "wrong"), "Noted as wrong.")
    row = json.loads(t.feedback.path.read_text().splitlines()[-1])
    check("row", (row["verdict"], row["words"], row["reply"], row["path"]),
          ("wrong", "how tall is Everest", "8,849 metres.", "claude"))
    hub.the_runs = [run("remember that the key is under the mat", "Okay.")]
    check("good", await ask(t, "good"), "Thanks, noted.")
    check("private", json.loads(t.feedback.path.read_text().splitlines()[-1])["words"], "[private, not stored]")
    for _ in range(8):
        await ask(t, "good")
    check("bounded", t.feedback.path.stat().st_size < 1200, True)

    # reading a pipeline run
    ev = [{"type": "run-start", "timestamp": "2026-12-28T19:00:00+00:00", "data": {}},
          {"type": "intent-start", "data": {"intent_input": "undo"}},
          {"type": "intent-end", "timestamp": "2026-12-28T19:00:01+00:00", "data": {"processed_locally": True,
           "intent_output": {"response": {"response_type": "action_done", "speech": {"plain": {"speech": "Ok"}}}}}}]
    r = app.read_run(ev)
    check("run", (r["words"], r["reply"], r["path"], r["voice"], r["end"] - r["start"]), ("undo", "Ok", "local", False, 1.0))
    check("sentences", len(voice.automation()["triggers"][0]["command"]) > 10, True)


asyncio.run(main())
print("all passed" if not bad else f"{bad} failed")
sys.exit(1 if bad else 0)
