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
        if path.startswith("/api/states/media_player."): return json.dumps({"state": self.s.get(path[12:], "idle"), "attributes": getattr(self, "a", {}).get(path[12:], {})}).encode(), ""
        return HA.get(self, path, limit)
mh = MHA(); mf = ss.AllegraFeed(mh, now=clk, bus=ss.EventBus(now=clk))
mh.s["media_player.on_the_go_speaker"] = "playing"; mh.s["media_player.tv_2"] = "off"; mf.poll(); assert mf.view()["music"] == "idle", "TV off: no music pose"
mh.s["media_player.tv_2"] = "idle"; mf.poll(); assert mf.view()["music"] == "playing", "TV on and a speaker plays"
mh.s["media_player.on_the_go_speaker"] = "idle"; mf.poll(); assert mf.view()["music"] == "idle"
mh.s["media_player.home_assistant_voice_0ad65f_media_player"] = "playing"; mf.poll(); assert mf.view()["music"] == "idle", "her own voice player does not count"
mh.a = {"media_player.home_assistant_voice_0ad65f": {"media_content_type": "music", "media_title": "VOGUE"}}
mh.s["media_player.home_assistant_voice_0ad65f"] = "playing"; mf.poll(); assert mf.view()["music"] == "playing", "Music Assistant music on the voice speaker counts"
mh.s["media_player.home_assistant_voice_0ad65f"] = "idle"; mf.poll(); assert mf.view()["music"] == "idle"
mh.a["media_player.tv_3"] = {"media_content_type": "music"}; mh.s["media_player.tv_3"] = "playing"; mf.poll(); assert mf.view()["music"] == "playing", "a Music Assistant player not in the app's list still counts"
mh.s["media_player.tv_3"] = "idle"
mh.a["media_player.tv_2"] = {"media_content_type": "movie"}; mh.s["media_player.tv_2"] = "playing"; mf.poll(); assert mf.view()["music"] == "idle", "a film on the TV is not music"
mh.a["media_player.tv_2"] = {"app_name": "Spotify"}; mf.poll(); assert mf.view()["music"] == "playing", "the TV's own Spotify counts"
mh.s["media_player.tv_2"] = "playing"; mf.poll(); assert mf.view()["music"] == "playing", "the TV itself playing counts"

# --- her words from the Phrasebook day file (reply text only, fresh only)
import os, tempfile
from datetime import datetime
pdir = tempfile.mkdtemp(); pnow = [3_000_000.0]
day = datetime.fromtimestamp(pnow[0]).strftime("%Y-%m-%d"); pfile = os.path.join(pdir, f"requests-{day}.jsonl")
pr = ss.PhraseReader(pdir, now=lambda: pnow[0])
assert pr.poll() is None, "no file yet"
def write(line, mtime):
    with open(pfile, "a") as f: f.write(line + "\n")
    os.utime(pfile, (mtime, mtime))
write(json.dumps({"time": "x", "request": "SECRET QUESTION", "started_by_person": "SECRET NAME", "reply": "It is sunny in Lund."}), pnow[0] - 100)
assert pr.poll() is None, "an old line is not replayed after a restart"
write(json.dumps({"request": "SECRET QUESTION 2", "reply": "  Mozart wrote it.  "}), pnow[0] - 2)
assert pr.poll() == "Mozart wrote it."
assert pr.poll() is None, "same line is not sent twice"
write("{half a line", pnow[0] - 1); assert pr.poll() is None
write(json.dumps({"request": "q", "reply": ""}), pnow[0]); assert pr.poll() is None, "empty reply ignored"
f2 = ss.AllegraFeed(ha, now=clk, bus=ss.EventBus(now=clk)); f2.set_reply("Mozart wrote it.")
rv = f2.view()["reply"]; assert rv["text"] == "Mozart wrote it." and "SECRET" not in json.dumps(f2.view())

# --- home stats: real readings only
class SHA:
    def get(self, path, limit=0):
        assert path == "/api/states"
        return json.dumps([
            {"entity_id": "sensor.living_temp", "state": "21.46", "attributes": {"device_class": "temperature", "unit_of_measurement": "\u00b0C", "friendly_name": "Living room temperature"}, "last_changed": "2026-12-15T10:00:00+00:00"},
            {"entity_id": "sensor.living_co2", "state": "812", "attributes": {"device_class": "carbon_dioxide", "unit_of_measurement": "ppm", "friendly_name": "Living room CO2"}, "last_changed": "2026-12-15T10:05:00+00:00"},
            {"entity_id": "sensor.bad", "state": "unavailable", "attributes": {"device_class": "temperature"}},
            {"entity_id": "sensor.cpu", "state": "12", "attributes": {"device_class": "power"}},
            {"entity_id": "person.someone", "state": "home", "attributes": {"friendly_name": "A Person"}},
            {"entity_id": "sensor.txt", "state": "abc", "attributes": {"device_class": "humidity"}}]).encode(), ""
hs = ss.HomeStats(SHA(), now=clk); assert hs.view()["rows"] == []; hs.poll(); v = hs.view()["rows"]
assert [r["kind"] for r in v] == ["Temperature", "CO2"] and v[0]["name"] == "Living room" and v[0]["value"] == 21.5 and v[1]["value"] == 812.0
assert "person" not in json.dumps(v) and "someone" not in json.dumps(v)

# --- timers from the Timers app: running, finished (rings 60 s), cancelled (vanishes early)
app = {"running": [{"name": "quick", "seconds_left": 10, "length": 10}]}
tf = ss.AllegraFeed(ha, now=clk, bus=ss.EventBus(now=clk), timers_url="http://x/api/timers", fetch=lambda u: app)
tf.poll(); tl = tf.view()["timers"]
assert len(tl) == 1 and tl[0]["label"] == "Timer quick" and 9 < tl[0]["due"] - clk.t < 11, tl
due0 = tl[0]["due"]
clk.t += 3; app["running"][0]["seconds_left"] = 7; tf.poll(); assert abs(tf.view()["timers"][0]["due"] - due0) < 0.5, "due stays steady"
clk.t += 7.5; app["running"] = []; tf.poll(); tl = tf.view()["timers"]
assert len(tl) == 1 and tl[0]["due"] <= clk.t and tl[0]["label"] == "Timer quick", "finished timer stays (left <= 0) so the page can ring"
clk.t += 30; tf.poll(); assert len(tf.view()["timers"]) == 1
clk.t += 31; tf.poll(); assert tf.view()["timers"] == [], "ringing ends after 60 s"
app["running"] = [{"name": "tea", "seconds_left": 300}]; clk.t += 3; tf.poll(); assert tf.view()["timers"][0]["label"] == "Timer tea"
clk.t += 3; app["running"] = []; tf.poll(); assert tf.view()["timers"] == [], "cancelled early: gone, no ring"
def boom(u): raise OSError("down")
tb = ss.AllegraFeed(ha, now=clk, bus=ss.EventBus(now=clk), timers_url="http://x", fetch=boom); tb.poll(); assert tb.view()["timers"] == [], "app down: no crash, no timers"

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
srvS = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(L(), www="screensaver/www", feed=feed3, stats=hs))
threading.Thread(target=srvS.serve_forever, daemon=True).start()
with urllib.request.urlopen(f"http://127.0.0.1:{srvS.server_port}/stats.json") as r: assert json.loads(r.read())["rows"][0]["kind"] == "Temperature"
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
