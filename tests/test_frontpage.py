"""Front page tests: a request's badge (local or Claude) from real pipeline events, the HTTP routes, art folder safety.
Run: python tests/test_frontpage.py"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "frontpage"))
import frontpage as fp  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


# real events of a run on the hub, 7 Dec 2026 17:23 ("what time is it": handled locally)
LOCAL = [
    {"type": "run-start", "data": {"pipeline": "p"}, "timestamp": "2026-12-07T16:23:38.942456+00:00"},
    {"type": "intent-start", "data": {"engine": "conversation.claude_conversation", "intent_input": "what time is it", "prefer_local_intents": True}, "timestamp": "2026-12-07T16:23:38.942533+00:00"},
    {"type": "intent-end", "data": {"processed_locally": True, "intent_output": {"response": {"speech": {"plain": {"speech": "5:23 PM"}}}, "conversation_id": "C1"}}, "timestamp": "2026-12-07T16:23:38.950056+00:00"},
    {"type": "run-end", "data": None, "timestamp": "2026-12-07T16:23:38.95+00:00"}]
CLAUDE = [
    {"type": "stt-end", "data": {"stt_output": {"text": "Is the living room air purifier on?"}}, "timestamp": "2026-12-07T16:30:00+00:00"},
    {"type": "intent-start", "data": {"intent_input": "Is the living room air purifier on?"}, "timestamp": "2026-12-07T16:30:00.100+00:00"},
    {"type": "intent-end", "data": {"processed_locally": False, "intent_output": {"response": {"speech": {"plain": {"speech": "Yes, it is on."}}}, "conversation_id": "C2"}}, "timestamp": "2026-12-07T16:30:06.600+00:00"}]

a = fp.shape_run(LOCAL, "typed")
check("local run: badge local", a and a["local"] is True)
check("local run: reply and words", a["reply"] == "5:23 PM" and a["text"] == "what time is it")
check("local run: ms from the timestamps", a["ms"] == 8)
b = fp.shape_run(CLAUDE, "voice")
check("claude run: badge claude", b and b["local"] is False)
check("claude run: words come from speech-to-text", b["text"] == "Is the living room air purifier on?")
check("claude run: 6.5 s", b["ms"] == 6500)
check("capture run (no intent-end) gives nothing", fp.shape_run(CLAUDE[:2], "voice") is None)
check("conversation id kept", b["conversation_id"] == "C2")


class FakeHub:
    def __init__(self):
        self.calls = []

    async def command(self, ctype, handler=None, **fields):
        self.calls.append((ctype, fields))
        if ctype == "assist_pipeline/pipeline/list":
            return {"preferred_pipeline": "pp"}
        if ctype == "todo/item/list":
            if fields["entity_id"] == "todo.broken":
                raise RuntimeError("not found")
            return {"items": [{"summary": "Milk", "status": "needs_action", "uid": "u1"}, {"summary": "Eggs", "status": "completed"}]}
        if ctype == "call_service" and fields.get("domain") == "weather":
            self.forecasts = getattr(self, "forecasts", 0) + 1
            return {"context": {}, "response": {"weather.w": {"forecast": [{"datetime": "2026-12-09T11:00:00+00:00", "condition": "snowy", "temperature": 1.5, "templow": -2, "precipitation": 9.1, "humidity": 90}] * 7}}}
        if ctype == "assist_pipeline/run":
            for e in LOCAL:
                await handler(e)
            return None
        return None


async def main():
    img = Path(tempfile.mkdtemp()) / "img"
    img.mkdir()
    (img / "idle.webp").write_bytes(b"RIFFxxxx")
    (Path(img).parent / "secret.txt").write_text("no")
    hub = FakeHub()
    front = fp.Front(hub, "assist_satellite.s", ["light.a", "light.b"], "switch.m", ["input_boolean.alarm_ringing"], img,
                     fan="fan.p", weather="weather.w", sensors=["sensor.news"], lists=["todo.shop", "todo.broken"],
                     buttons=fp.Buttons(img.parent / "buttons.json"))
    front.states = {"light.a": {"state": "off", "name": "A lamp"},
                    "fan.p": fp.shape_state({"entity_id": "fan.p", "state": "on", "attributes": {"friendly_name": "Purifier", "preset_modes": ["auto", "sleep"], "secret": "x"}})}
    check("shape_state keeps only listed attributes", front.states["fan.p"]["attrs"] == {"preset_modes": ["auto", "sleep"]})
    check("new entities are watched", {"fan.p", "weather.w", "sensor.news", "todo.shop"} <= front.watch)
    async with TestClient(TestServer(fp.make_app(front))) as c:
        r = await c.get("/")
        check("page served (search bar + canvas)", r.status == 200 and 'id="q"' in await r.text() and 'id="canvas"' in await r.text())
        r = await c.get("/img/idle.webp")
        check("art served", r.status == 200)
        r = await c.get("/img/..%2Fsecret.txt")
        check("path outside the art folder refused", r.status in (403, 404))
        r = await c.get("/img/missing.webp")
        check("missing art is 404", r.status == 404)
        r = await c.get("/api/state")
        check("state lists lights", (await r.json())["lights"] == ["light.a", "light.b"])
        r = await c.post("/api/say", json={"text": "what time is it"})
        j = await r.json()
        check("say returns the badge data", r.status == 200 and j["local"] is True and j["reply"] == "5:23 PM")
        check("say used the preferred pipeline at the intent stage only", any(k == "assist_pipeline/run" and f["pipeline"] == "pp" and f["start_stage"] == "intent" and f["end_stage"] == "intent" for k, f in hub.calls))
        r = await c.post("/api/say", json={"text": "  "})
        check("empty text refused", r.status == 400)
        r = await c.post("/api/light", json={"entity": "light.hidden", "action": "toggle"})
        check("unlisted light refused", r.status == 403)
        r = await c.post("/api/light", json={"entity": "light.a", "action": "explode"})
        check("bad action refused", r.status == 400)
        r = await c.post("/api/light", json={"entity": "light.a", "action": "toggle"})
        check("listed light accepted", r.status == 200 and ("call_service", {"domain": "light", "service": "toggle", "service_data": {"entity_id": "light.a"}}) in hub.calls)
        r = await c.post("/api/light_set", json={"entities": ["light.a"], "brightness": 40, "kelvin": 9000})
        check("brightness and warmth set, warmth kept in range", r.status == 200 and hub.calls[-1] == ("call_service", {"domain": "light", "service": "turn_on", "service_data": {"entity_id": ["light.a"], "brightness_pct": 40, "color_temp_kelvin": 6500}}))
        n = len(hub.calls)
        for bad, code in (({"entities": ["light.a", "light.hidden"], "brightness": 10}, 403), ({"entities": [], "brightness": 10}, 403),
                          ({"entities": ["light.a"], "brightness": 0}, 400), ({"entities": ["light.a"], "brightness": "50"}, 400),
                          ({"entities": ["light.a"], "effect": "nope"}, 400), ({"entities": ["light.a"]}, 400)):
            r = await c.post("/api/light_set", json=bad)
            check(f"refused: {bad}", r.status == code and len(hub.calls) == n)
        r = await c.post("/api/lights_off", json={})
        check("all lights off: only the listed lights", r.status == 200 and hub.calls[-1] == ("call_service", {"domain": "light", "service": "turn_off", "service_data": {"entity_id": front.lights}}))
        r = await c.get("/fonts/Xmind-Regular.woff2")
        check("font served", r.status == 200)
        r = await c.post("/api/fan", json={"action": "preset", "preset": "sleep"})
        check("purifier preset accepted", r.status == 200 and ("call_service", {"domain": "fan", "service": "set_preset_mode", "service_data": {"entity_id": "fan.p", "preset_mode": "sleep"}}) in hub.calls)
        r = await c.post("/api/fan", json={"action": "preset", "preset": "turbo-hack"})
        check("unknown preset refused", r.status == 400)
        r = await c.post("/api/fan", json={"action": "explode"})
        check("bad purifier action refused", r.status == 400)
        r = await c.post("/api/fan", json={"action": "toggle"})
        check("purifier toggle", r.status == 200 and ("call_service", {"domain": "fan", "service": "toggle", "service_data": {"entity_id": "fan.p"}}) in hub.calls)
        r = await c.get("/api/lists")
        j = await r.json()
        check("lists: items read", j["todo.shop"]["items"][0]["summary"] == "Milk" and len(j["todo.shop"]["items"]) == 2)
        check("lists: a broken list gives null, not an error", r.status == 200 and j["todo.broken"]["items"] is None)
        r = await c.get("/api/forecast")
        j = await r.json()
        check("forecast: 5 days, only listed fields", len(j["days"]) == 5 and "humidity" not in j["days"][0] and j["days"][0]["condition"] == "snowy")
        await c.get("/api/forecast")
        check("forecast: second read within 10 min uses the cache", hub.forecasts == 1)
        check("forecast asked with return_response", any(k == "call_service" and f.get("return_response") for k, f in hub.calls))
        r = await c.get("/")
        check("page has no screen-height text sizes", "cqh" not in await r.text())
        r = await c.get("/api/buttons", headers={"X-Remote-User-Id": "manfred-id"})
        j = await r.json()
        check("buttons: nothing saved at first", j["buttons"] == [] and j["set"] is False)
        r = await c.put("/api/buttons", json={"buttons": ["light:light.a", "list:todo.shop", "ask:What's the weather tomorrow?", "light:light.a"]}, headers={"X-Remote-User-Id": "manfred-id"})
        check("buttons: saved, duplicates dropped", r.status == 200 and (await r.json())["buttons"] == ["light:light.a", "list:todo.shop", "ask:What's the weather tomorrow?"])
        r = await c.get("/api/buttons", headers={"X-Remote-User-Id": "alice-id"})
        check("buttons: each person has their own canvas", (await r.json())["buttons"] == [])
        r = await c.put("/api/buttons", json={"buttons": ["<script>:x"]}, headers={"X-Remote-User-Id": "manfred-id"})
        check("buttons: unknown kind refused", r.status == 400)
        r = await c.put("/api/buttons", json={"buttons": ["light:x"] * 1 + [f"ask:q{i}" for i in range(45)]}, headers={"X-Remote-User-Id": "manfred-id"})
        check("buttons: more than 40 refused", r.status == 400)
        check("buttons: kept on disk", "manfred-id" in json.loads((img.parent / "buttons.json").read_text()))
        check("buttons: survive a restart", fp.Buttons(img.parent / "buttons.json").get("manfred-id")[0] == "light:light.a")
        # a second typed request continues the conversation
        await c.post("/api/say", json={"text": "and again"})
        check("typed follow-up keeps the conversation id", any(f.get("conversation_id") == "C1" for k, f in hub.calls if k == "assist_pipeline/run"))
    # state events: voice run is read when the satellite starts speaking
    got = []
    q = asyncio.Queue()
    front.listeners.add(q)
    await front.on_event({"variables": {"trigger": {"entity_id": "light.a", "to_state": {"entity_id": "light.a", "state": "on", "attributes": {"friendly_name": "A lamp"}}}}})
    kind, data = q.get_nowait()
    check("light change pushed to listeners", kind == "state" and data["state"] == "on")
    await front.on_event({"variables": {"trigger": {"entity_id": "sensor.unrelated", "to_state": {"entity_id": "sensor.unrelated", "state": "1", "attributes": {}}}}})
    check("unlisted entity ignored", q.empty())
    # voice run is read only for an answer (processing -> responding), not for announcements or while an alarm rings
    calls = []
    front.voice_run = lambda: calls.append(1) or asyncio.sleep(0)
    sat = lambda st: {"variables": {"trigger": {"entity_id": "assist_satellite.s", "to_state": {"entity_id": "assist_satellite.s", "state": st, "attributes": {}}}}}
    front.states["assist_satellite.s"] = {"state": "processing", "name": "s"}
    await front.on_event(sat("responding")); await asyncio.sleep(0)
    check("answer: voice run read once", len(calls) == 1)
    front.states["assist_satellite.s"] = {"state": "idle", "name": "s"}
    await front.on_event(sat("responding")); await asyncio.sleep(0)
    check("announcement (idle -> responding): no read", len(calls) == 1)
    front.states["assist_satellite.s"] = {"state": "processing", "name": "s"}
    front.states["input_boolean.alarm_ringing"] = {"state": "on", "name": "a"}
    await front.on_event(sat("responding")); await asyncio.sleep(0)
    check("alarm ringing: no read", len(calls) == 1)



async def doodles():
    repo, share = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    (repo / "captions.json").write_text('[{"date":"2027-01-09","caption":"repo"},{"date":"2027-02-01","to":"2027-02-03","caption":"no painting"}]')
    (repo / "2027-01-09.webp").write_bytes(b"RIFFrepo")
    (share / "captions.json").write_text('[{"date":"2027-01-09","caption":"hub","file":"nine.png"},{"date":"2027-03-01","file":"../x.png"},"junk"]')
    (share / "nine.png").write_bytes(b"hubpng")
    got = fp.read_doodles([repo, share, repo / "missing"])
    check("doodles: hub wins, days without a painting and bad names left out",
          got == [{"from": "2027-01-09", "to": "2027-01-09", "caption": "hub", "src": "doodle/nine.png"}])
    front = fp.Front(FakeHub(), "assist_satellite.s", [], "switch.m", [], tempfile.mkdtemp(),
                     buttons=fp.Buttons(Path(tempfile.mkdtemp()) / "b.json"), doodle_dirs=[repo, share])
    async with TestClient(TestServer(fp.make_app(front))) as c:
        check("doodles: listed", len((await (await c.get("/api/doodles")).json())["doodles"]) == 1)
        check("doodles: painting served", await (await c.get("/doodle/nine.png")).read() == b"hubpng")
        check("doodles: nothing else served", (await c.get("/doodle/captions.json")).status == 404)
        for name in ("home-scene-day", "home-scene-night", "home-search-day", "home-search-night", "home-paper",
                     "home-lights", "home-listen", "home-today", "home-clock", "home-lists", "home-air", "home-play", "home-settings"):
            check("served: " + name, (await c.get(f"/art/{name}.webp")).status == 200)


async def consistency():
    async def fetch(url):
        return {"running": [{"name": "quick", "seconds_left": 61.7}]}
    hub = FakeHub()
    front = fp.Front(hub, "assist_satellite.s", [], "switch.m", [], tempfile.mkdtemp(), buttons=fp.Buttons(Path(tempfile.mkdtemp()) / "b.json"),
                     music=["media_player.v", "media_player.s"], timers_url="http://t", party_port=8177, fetch=fetch)
    front.states["media_player.v"] = {"state": "playing", "attrs": {"volume_level": 0.85}}
    front.states["media_player.s"] = {"state": "playing", "attrs": {}}
    async with TestClient(TestServer(fp.make_app(front))) as c:
        j = await (await c.get("/api/timers")).json()
        check("timers: read from the Timers app", j["running"] == [{"name": "quick", "seconds_left": 61}])
        r = await c.post("/api/music", json={"action": "up"})
        check("volume capped at 90 %", r.status == 200 and hub.calls[-1][1]["service_data"]["volume_level"] == 0.9)
        await c.post("/api/music", json={"action": "next"})
        check("next goes to the Voice speaker while it plays", hub.calls[-1][1]["service_data"]["entity_id"] == "media_player.v")
        front.states["media_player.v"]["state"] = "idle"
        await c.post("/api/music", json={"action": "next"})
        check("next goes to Spotify when only Spotify plays", hub.calls[-1][1]["service_data"]["entity_id"] == "media_player.s")
        n = len(hub.calls)
        r = await c.post("/api/music", json={"action": "up"})
        check("volume refused when the playing Spotify has none", r.status == 400 and len(hub.calls) == n)
        front.states["media_player.s"]["attrs"] = {"volume_level": 0.3}
        await c.post("/api/music", json={"action": "up"})
        check("volume follows the music to Spotify", hub.calls[-1][1]["service_data"] == {"entity_id": "media_player.s", "volume_level": 0.4})
        r = await c.post("/api/alarm_stop", json={})
        check("alarm stop turns the ringing flag off", r.status == 200 and hub.calls[-1][1]["service"] == "turn_off"
              and hub.calls[-1][1]["service_data"]["entity_id"] == "input_boolean.alarm_ringing")
        r = await c.post("/api/alarm_stop", data="x", headers={"Content-Type": "text/plain"})
        check("alarm stop refuses a plain cross-site post", r.status == 400)
        r = await c.post("/api/music", json={"action": "stop_everything"})
        check("unknown music action refused", r.status == 400)
        r = await c.put("/api/buttons", json={"buttons": ["music:home", "timers:all", "party:games"]})
        check("new button kinds accepted", r.status == 200)
        r = await c.put("/api/buttons", json={"buttons": ["cat:lights", "ask:hi"]})
        check("categories accepted", r.status == 200)
        check("saved is remembered as set", (await (await c.get("/api/buttons")).json())["set"] is True)


async def lights_menu():
    hub = FakeHub()
    front = fp.Front(hub, "assist_satellite.s", ["light.group", "light.hall"], "switch.m", [], tempfile.mkdtemp(), buttons=fp.Buttons(Path(tempfile.mkdtemp()) / "b.json"))
    front.read_groups([{"entity_id": "light.group", "state": "off", "attributes": {"entity_id": ["light.bulb1", "light.bulb2"]}},
                       {"entity_id": "light.hall", "state": "off", "attributes": {}}])
    check("a listed group's lamps are watched", {"light.bulb1", "light.bulb2"} <= front.watch and front.snapshot()["groups"] == {"light.group": ["light.bulb1", "light.bulb2"]})
    async with TestClient(TestServer(fp.make_app(front))) as c:
        r = await c.post("/api/light_set", json={"entities": ["light.bulb2"], "brightness": 30})
        check("one lamp of a group can be set", r.status == 200 and hub.calls[-1][1]["service_data"] == {"entity_id": ["light.bulb2"], "brightness_pct": 30})
        r = await c.post("/api/light", json={"entity": "light.bulb1", "action": "off"})
        check("one lamp of a group can be switched", r.status == 200)
        r = await c.post("/api/light", json={"entity": "light.other", "action": "on"})
        check("a lamp outside the listed groups is still refused", r.status == 403)
        await c.post("/api/lights_off", json={})
        check("all off stays on the listed lights", hub.calls[-1][1]["service_data"]["entity_id"] == ["light.group", "light.hall"])
        for path in ("/lights.js", "/lights.css", "/art/sun.webp", "/fonts/Cormorant-600.woff2"):
            check(f"served: {path}", (await c.get(path)).status == 200)
        check("nothing outside the art folder", (await c.get("/art/..%2Findex.html")).status == 404)


asyncio.run(main())
asyncio.run(doodles())
asyncio.run(consistency())
asyncio.run(lights_menu())
print(f"\n{'all frontpage tests pass' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
