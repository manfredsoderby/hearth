"""Allegra moments on the hub side: event bus (rarity), feed derivations (done, gust), the /event door. Run: python tests/test_allegra_events.py"""
import json, sys, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, "screensaver")
import screensaver as ss

class Clock:
    t = 2_000_000.0
    def __call__(self): return self.t
clk = Clock()

# --- bus: caps, defaults, minimum gaps (rare ones stay rare)
bus = ss.EventBus(now=clk)
assert bus.emit("sorry") and bus.view()[-1]["sec"] == 8
clk.t += 6; assert bus.emit("sorry", 999) and bus.view()[-1]["sec"] == 15, "length capped"
clk.t += 1; assert not bus.emit("sorry"), "too soon after the last sorry"
assert not bus.emit("nonsense") and not bus.emit("__class__")
assert bus.emit("delight"); clk.t += 599; assert not bus.emit("delight"); clk.t += 2; assert bus.emit("delight"), "delight: one per 10 min"
assert bus.emit("gust"); clk.t += 10000; assert not bus.emit("gust"); clk.t += 1000; assert bus.emit("gust"), "gust: one per 3 h"
seqs = [e["seq"] for e in bus.view()]; assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
clk.t += 500; assert all(e["ago"] < 120 for e in bus.view()), "old events drop out"

# --- feed derivations
class HA:
    def __init__(self): self.s = {}
    def get(self, path, limit=0):
        if path == "/api/config": return b'{"time_zone":"UTC"}', ""
        eid = path[12:]
        return json.dumps({"state": self.s.get(eid, "idle")}).encode(), ""
    def post(self, path, data, limit=0): return json.dumps({"service_response": {"todo.alarms": {"items": []}}}).encode(), ""
ha = HA(); sat = ss.AllegraFeed.DEFAULTS["sat"]
bus2 = ss.EventBus(now=clk)
feed = ss.AllegraFeed(ha, now=clk, bus=bus2, rng=lambda: 0.5)
def step(state, dt=1.0):
    clk.t += dt; ha.s[sat] = state; feed.poll()
step("idle"); step("processing"); step("responding"); step("idle")
assert [e["name"] for e in bus2.view()] == ["done"], "a short spoken reply is a Done"
clk.t += 5
step("responding"); step("responding"); step("responding"); step("responding"); step("idle")
assert [e["name"] for e in bus2.view()].count("done") == 1, "a long reply is not a Done"
ha.s["input_boolean.alarm_ringing"] = "on"; clk.t += 5; step("responding"); step("idle")
assert [e["name"] for e in bus2.view()].count("done") == 1, "no Done while an alarm rings"
ha.s["input_boolean.alarm_ringing"] = "off"
# gust only when calm, rare
feed_g = ss.AllegraFeed(ha, now=clk, bus=ss.EventBus(now=clk), rng=lambda: 0.0)
step("listening"); feed_g.poll(); assert not [e for e in feed_g.bus.view() if e["name"] == "gust"], "not while she listens"
ha.s[sat] = "idle"; feed_g.poll(); assert [e["name"] for e in feed_g.bus.view()] == ["gust"]
feed_g.poll(); assert len(feed_g.bus.view()) == 1, "once"
assert set(feed_g.view()) >= {"sat", "events", "timers", "night"} and "token" not in json.dumps(feed_g.view()).lower()

# --- music rule: TV on AND something plays at home
class MHA(HA):
    def get(self, path, limit=0):
        if path.startswith("/api/states/media_player."): return json.dumps({"state": self.s.get(path[12:], "idle")}).encode(), ""
        return HA.get(self, path, limit)
mh = MHA(); mf = ss.AllegraFeed(mh, now=clk, bus=ss.EventBus(now=clk))
mh.s["media_player.on_the_go_speaker"] = "playing"; mh.s["media_player.tv_2"] = "off"; mf.poll(); assert mf.view()["music"] == "idle", "TV off: no music pose"
mh.s["media_player.tv_2"] = "idle"; mf.poll(); assert mf.view()["music"] == "playing", "TV on and a speaker plays"
mh.s["media_player.on_the_go_speaker"] = "idle"; mf.poll(); assert mf.view()["music"] == "idle"
mh.s["media_player.home_assistant_voice_0ad65f_media_player"] = "playing"; mf.poll(); assert mf.view()["music"] == "idle", "her own voice player does not count"
mh.s["media_player.tv_2"] = "playing"; mf.poll(); assert mf.view()["music"] == "playing", "the TV itself playing counts"

# --- the /event door
class L:
    photos = []
    def public(self): return {"photos": [], "settings": {}}
    def status(self): return {}
feed3 = ss.AllegraFeed(ha, now=clk, bus=ss.EventBus(now=clk))
def serve(key):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(L(), www="screensaver/www", feed=feed3, event_key=key))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"
def post(base, body, key=None):
    h = {"X-Hearth-Key": key} if key is not None else {}
    req = urllib.request.Request(base + "/event", data=body if isinstance(body, bytes) else json.dumps(body).encode(), method="POST", headers=h)
    try:
        with urllib.request.urlopen(req) as r: return r.status, r.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()
srv0, b0 = serve("")
assert post(b0, {"name": "sorry"}, "")[0] == 403 and post(b0, {"name": "sorry"})[0] == 403, "no key set = door shut"
srv, b = serve("k-123")
assert post(b, {"name": "sorry"}, "wrong")[0] == 403 and post(b, {"name": "sorry"})[0] == 403
assert post(b, {"name": "sorry", "sec": 5}, "k-123") == (200, "ok")
assert post(b, {"name": "sorry"}, "k-123")[1].startswith("too soon")
assert post(b, {"name": "rm -rf"}, "k-123")[0] == 400 and post(b, b"{not json", "k-123")[0] == 400 and post(b, b"[]", "k-123")[0] == 400
assert post(b, {"name": "confuse", "sec": "x"}, "k-123")[0] == 200
with urllib.request.urlopen(b + "/allegra.json") as r:
    d = json.loads(r.read()); assert [e["name"] for e in d["events"]] == ["sorry", "confuse"] and "k-123" not in json.dumps(d)
with urllib.request.urlopen(b + "/allegra-moments.js") as r: assert b"HearthMoments" in r.read()
# --- /reply (what she said, shown under her) and the fonts
def post_to(base, path, body, key=None):
    h = {"X-Hearth-Key": key} if key is not None else {}
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST", headers=h)
    try:
        with urllib.request.urlopen(req) as r: return r.status
    except urllib.error.HTTPError as e: return e.code
assert post_to(b0, "/reply", {"text": "hi"}, "") == 403 and post_to(b, "/reply", {"text": "hi"}, "wrong") == 403
assert post_to(b, "/reply", {"text": ""}, "k-123") == 400 and post_to(b, "/reply", {"text": 5}, "k-123") == 400
assert post_to(b, "/reply", {"text": "Done.\n  Lights are on  " + "x" * 400}, "k-123") == 200
with urllib.request.urlopen(b + "/allegra.json") as r:
    rp = json.loads(r.read())["reply"]; assert rp["text"].startswith("Done. Lights are on x") and len(rp["text"]) == 300 and rp["ago"] < 5
clk.t += 31
with urllib.request.urlopen(b + "/allegra.json") as r: assert "reply" not in json.loads(r.read()), "a reply fades from the feed after 30 s"
with urllib.request.urlopen(b + "/fonts/Xmind-Light.woff2") as r: assert r.read(4) == b"wOF2"
with urllib.request.urlopen(b + "/fonts/OFL.txt") as r: assert b"Open Font License" in r.read()
srv.shutdown(); srv0.shutdown()
print("allegra events: all tests passed")
