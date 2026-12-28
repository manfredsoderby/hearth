"""Screensaver photos app: collection parsing, filtering, budget, pings, key never leaks. Run: python tests/test_screensaver.py"""
import json, os, re, sys, tempfile, time, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, "screensaver")
import screensaver as ss
ss.INGRESS_PROXY = "127.0.0.1"      # the test stands in for Home Assistant's sidebar proxy

KEY = "SECRET-KEY-must-never-leak"


def photo(i, w=6000, h=4000, **kw):
    p = {"id": f"p{i}", "width": w, "height": h, "color": "#336699", "alt_description": "a hill",
         "urls": {"raw": f"https://images.unsplash.com/photo-{i}?ixid=abc{i}"},
         "user": {"name": f"Name {i}", "username": f"u{i}", "links": {"html": f"https://unsplash.com/@u{i}"}},
         "links": {"html": f"https://unsplash.com/photos/p{i}",
                   "download_location": f"https://api.unsplash.com/photos/p{i}/download?ixid=abc{i}"}}
    p.update(kw)
    return p


class Fake:
    def __init__(self, pages, status=200):
        self._key = KEY
        self.pages, self.status, self.calls, self.remaining = pages, status, [], "49"

    def get(self, url):
        assert KEY not in url, "key must never be in a url"
        self.calls.append(url)
        if "/download" in url:
            return 200, b"{}"
        if self.status != 200:
            return self.status, b""
        page = int(re.search(r"[?&]page=(\d+)", url).group(1))
        return 200, json.dumps(self.pages[page - 1] if page <= len(self.pages) else []).encode()


class Clock:
    t = 1_000_000.0
    def __call__(self):
        return self.t


# collection setting
assert ss.parse_collection("https://unsplash.com/collections/AbC12_x/city-views") == "AbC12_x"
assert ss.parse_collection(" 317099 ") == "317099"
assert ss.parse_collection("not a link!") == ""

# entries: landscape only, no Unsplash+, hotlink keeps ixid, utm on links
assert ss.to_entry(photo(1, 3000, 4000), "fill") is None, "portrait left out"
assert ss.to_entry(photo(2, premium=True), "fill") is None, "Unsplash+ left out"
assert ss.to_entry(photo(3, urls={"raw": "https://evil.example/x?ixid=1"}), "fill") is None
e = ss.to_entry(photo(4), "fill")
assert e["src"].startswith("https://images.unsplash.com/photo-4?ixid=abc4&") and "fit=crop" in e["src"] and "w=1920" in e["src"]
assert "fit=max" in ss.to_entry(photo(4), "fit")["src"]
assert e["profile"] == "https://unsplash.com/@u4?utm_source=hearth&utm_medium=referral"
assert e["link"].endswith("?utm_source=hearth&utm_medium=referral")

# refresh over two pages, cap, pings spread out, budget respected
tmp = tempfile.mkdtemp()
clock = Clock()
pages = [[photo(i) for i in range(30)], [photo(i) for i in range(30, 45)] + [photo(99, 1000, 2000)]]
fake = Fake(pages)
lib = ss.Library(fake, "coll1", {"max_photos": 40, "refresh_hours": 24}, data_dir=tmp, now=clock)
assert lib.due()
assert lib.refresh_now() and len(lib.photos) == 40 and len(fake.calls) == 2, (len(lib.photos), fake.calls)
assert not lib.due(), "not due again until refresh_hours"
pub = lib.public()
assert all("_ping" not in p for p in pub["photos"]), "download links not public"
assert pub["settings"] == {"seconds": 60, "fade": 3, "fit": "fill"}
assert lib.ping_one() and not lib.ping_one(), "second ping must wait PING_EVERY"
clock.t += ss.PING_EVERY
assert lib.ping_one() and len(lib.pinged) == 2
# budget: at most REQUEST_BUDGET API requests per hour, whatever happens
for _ in range(200):
    clock.t += ss.PING_EVERY / 100   # try much faster than allowed
    lib.ping_one()
hour = [u for u in fake.calls]
assert len(hour) <= ss.REQUEST_BUDGET

# restart: list and pings come back from disk; already pinged photos are not pinged again
lib2 = ss.Library(Fake(pages), "coll1", {"max_photos": 40}, data_dir=tmp, now=clock)
assert len(lib2.photos) == 40 and lib.pinged <= lib2.pinged
assert all(pid not in lib2.pinged for pid in lib2.queue)
# a different collection does not reuse the old list
assert ss.Library(Fake(pages), "other", {}, data_dir=tmp, now=clock).photos == []

# errors: old list kept, clear message, retry after an hour
bad = ss.Library(Fake(pages, status=401), "coll1", {"max_photos": 40}, data_dir=tmp, now=clock)
assert not bad.refresh_now() and "401" in bad.error and len(bad.photos) == 40, "old list stays in use"
assert not bad.due(); clock.t += ss.RETRY_AFTER_ERROR; assert bad.due()
assert not ss.Library(Fake([[photo(1, 100, 200)]]), "c", {}, data_dir=tempfile.mkdtemp(), now=clock).refresh_now()

# no collection or no key: never calls Unsplash
idle = ss.Library(Fake(pages), "", {}, data_dir=tempfile.mkdtemp(), now=clock)
assert not idle.due()

# HTTP: page, list, credits, status; the key never appears in any answer
srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(lib, www="screensaver/www"))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
def get(path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    with urllib.request.urlopen(req) as r:
        return r.status, r.read().decode()
for path in ("/", "/saver", "/photos.json", "/status.json", "/credits"):
    code, body = get(path)
    assert code == 200 and KEY not in body and "api.unsplash.com" not in body, path
assert "hearthStop" in get("/")[1]
assert json.loads(get("/photos.json")[1])["photos"][0]["src"].startswith("https://images.unsplash.com/")
assert "Name 0" in get("/credits")[1] and "utm_source=hearth" in get("/credits")[1]
assert "Credits" in get("/", {"X-Ingress-Path": "/api/hassio_ingress/x"})[1], "sidebar opens the credits page"
assert json.loads(get("/status.json")[1])["key_set"] is True
srv.shutdown()

# ---- now playing ----
TOKEN = "SUPERVISOR-TOKEN-never-leaks"
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 fake"
class FakeHA:
    def __init__(self):
        self._token = TOKEN; self.calls = []
        self.states = {"media_player.spotify_x": {"entity_id": "media_player.spotify_x", "state": "playing", "attributes": {
            "media_title": "Sunlit Horizon", "media_artist": "Aura Collective", "media_album_name": "Fields",
            "media_duration": 225, "media_position": 80, "media_position_updated_at": "2026-12-10T12:00:00+00:00",
            "media_content_id": "spotify:track:4uLU6hMCjMI75M1A2tKUQC", "media_content_type": "music",
            "entity_picture": "/api/media_player_proxy/media_player.spotify_x?token=abc123&cache=9"}},
            "media_player.tv": {"entity_id": "media_player.tv", "state": "off", "attributes": {}}}
    def get(self, path, limit=0):
        self.calls.append(path)
        if path.startswith("/api/states/"):
            return json.dumps(self.states[path[12:]]).encode(), "application/json"
        if path.startswith("/api/media_player_proxy/"):
            return WEBP, "image/webp"
        raise ValueError(path)
from datetime import datetime
fake_ha = FakeHA()
t_upd = datetime.fromisoformat("2026-12-10T12:00:00+00:00").timestamp()
np = ss.NowPlaying(fake_ha, ["media_player.tv", "media_player.spotify_x", "light.bad"], now=lambda: t_upd + 10)
assert np.players == ["media_player.tv", "media_player.spotify_x"], "only media players are read"
np.poll()
v = np.view()
assert v["state"] == "playing" and v["title"] == "Sunlit Horizon" and v["spotify"] is True
assert abs(v["position"] - 90) < 0.01, "position moves on since the last update"
assert v["link"] == "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"
assert v["art"].startswith("art/") and "abc123" not in json.dumps(v) and "media_player_proxy" not in json.dumps(v)
assert np.cover(v["art"][4:]) == (WEBP, "image/webp")
np.poll(); assert sum("media_player_proxy" in c for c in fake_ha.calls) == 1, "cover fetched once per track"
fake_ha.states["media_player.spotify_x"]["state"] = "idle"; np.poll(); assert np.view() == {"state": "idle"}
assert ss.spotify_link("spotify:track:../../x") == "" and ss.spotify_link("http://evil") == ""
fake_ha.states["media_player.spotify_x"]["state"] = "playing"; np.poll()

tmpd = tempfile.mkdtemp()
srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(lib, www="screensaver/www", nowplaying=np, data_dir=tmpd))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
body = get("/nowplaying.json")[1]
assert TOKEN not in body and "abc123" not in body and json.loads(body)["title"] == "Sunlit Horizon"
with urllib.request.urlopen(base + "/" + json.loads(body)["art"]) as r:
    assert r.read() == WEBP and r.headers["Content-Type"] == "image/webp"
assert "HearthNowPlaying" in get("/nowplaying.js")[1]
class FakeHA:
    def __init__(self): self.calls = []
    def get(self, path, limit=0):
        self.calls.append(path)
        eid = path.rsplit("/", 1)[-1]
        if eid == "boom.x": raise OSError("down")
        return json.dumps({"state": {"assist_satellite.home_assistant_voice_0ad65f_assist_satellite": "listening"}.get(eid, "off")}).encode(), "application/json"
    def post(self, path, data, limit=0):
        assert path.startswith("/api/services/todo/get_items") and data["entity_id"] == "todo.alarms"
        soon = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + 90))
        return json.dumps({"service_response": {"todo.alarms": {"items": [
            {"summary": "Timer 1 minute", "due": soon, "status": "needs_action"}, {"summary": "no due"}, {"summary": "old", "due": "2001-01-01T00:00:00"}]}}}).encode(), ""
fha = FakeHA()
feed = ss.AllegraFeed(fha, {"mute": "switch.other", "alarm": "", "music": "bad"})   # unknown keys (music is now a rule, not an entity) are ignored
assert feed.entities["mute"] == "switch.other" and feed.entities["alarm"].startswith("input_boolean") and "music" not in feed.entities and feed.tv.startswith("media_player.")
assert not feed.wanted() and feed.view()["sat"] is None and feed.wanted()
_get = fha.get
fha.get = lambda path, limit=0: (b'{"time_zone": "UTC"}', "") if path == "/api/config" else _get(path, limit)
feed.poll(); v = feed.view()
assert len(v["timers"]) == 1 and v["timers"][0]["label"] == "Timer 1 minute" and 60 < v["timers"][0]["due"] - time.time() < 120
assert v["sat"] == "listening" and v["mute"] == "off" and "token" not in json.dumps(v).lower()
feed.entities["alarm"] = "boom.x"; feed.poll(); assert feed.view()["alarm"] is None
srv2 = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(lib, www="screensaver/www", feed=feed))
threading.Thread(target=srv2.serve_forever, daemon=True).start()
with urllib.request.urlopen(f"http://127.0.0.1:{srv2.server_port}/allegra.json") as r:
    assert json.loads(r.read())["sat"] == "listening"
try:
    urllib.request.urlopen(f"http://127.0.0.1:{srv2.server_port}/allegra"); raise SystemExit("allegra page should be 404 without the file")
except urllib.error.HTTPError as e:
    assert e.code == 404
ap = os.path.join(tempfile.mkdtemp(), "a.html"); open(ap, "w").write("<html>plant</html>")
srv3 = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(lib, www="screensaver/www", allegra_page=ap))
threading.Thread(target=srv3.serve_forever, daemon=True).start()
with urllib.request.urlopen(f"http://127.0.0.1:{srv3.server_port}/allegra") as r:
    assert r.read() == b"<html>plant</html>"
class SunHA:
    def __init__(self, elev=None, state="below_horizon", fail=False): self.elev, self.state, self.fail = elev, state, fail
    def get(self, path, limit=0):
        if path == "/api/config": return b'{"time_zone": "Europe/Stockholm"}', ""
        if self.fail: raise OSError("down")
        attrs = {} if self.elev is None else {"elevation": self.elev}
        return json.dumps({"state": self.state, "attributes": attrs}).encode(), ""
for elev, want in ((30, 0.0), (2, 0.0), (-2, 0.5), (-6, 1.0), (-20, 1.0)):
    nl = ss.NightLevel(SunHA(elev)); nl.poll(); assert nl.level() == want and nl.source == "sun", (elev, nl.level())
nl = ss.NightLevel(SunHA(None, "below_horizon")); nl.poll(); assert nl.level() == 1.0
nl = ss.NightLevel(SunHA(None, "above_horizon")); nl.poll(); assert nl.level() == 0.0
noon = 1766404800  # 2025-12-22 12:00 UTC = 13:00 Stockholm
nl = ss.NightLevel(SunHA(fail=True), now=lambda: noon); nl.poll(); assert nl.level() == 0.0 and nl.source == "hours"
nl = ss.NightLevel(SunHA(fail=True), now=lambda: noon + 10 * 3600); nl.poll(); assert nl.level() == 1.0   # 23:00 Stockholm
class FakeLib:
    def __init__(self, tag): self.photos = [tag]; self.tag = tag
    def public(self): return {"photos": [self.tag], "settings": {}}
nlv = ss.NightLevel(SunHA(-10)); nlv.poll()
srv4 = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(FakeLib("day"), www="screensaver/www", night=nlv, lib_night=FakeLib("night")))
threading.Thread(target=srv4.serve_forever, daemon=True).start()
with urllib.request.urlopen(f"http://127.0.0.1:{srv4.server_port}/photos.json") as r:
    d = json.loads(r.read()); assert d["photos"] == ["night"] and d["night"] == 1.0
nlv2 = ss.NightLevel(SunHA(20)); nlv2.poll()
srv5 = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(FakeLib("day"), www="screensaver/www", night=nlv2, lib_night=FakeLib("night")))
threading.Thread(target=srv5.serve_forever, daemon=True).start()
with urllib.request.urlopen(f"http://127.0.0.1:{srv5.server_port}/photos.json") as r:
    d = json.loads(r.read()); assert d["photos"] == ["day"] and d["night"] == 0.0
assert "data-pill" in get("/home")[1] and "hearthStop" in get("/home")[1]
def post(path, data, headers=None):
    req = urllib.request.Request(base + path, data=data, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
assert post("/card", WEBP) == 403, "no upload from the home network port"
assert post("/card", b"<html>", {"X-Ingress-Path": "/x"}) == 415, "only WebP"
assert post("/card", WEBP, {"X-Ingress-Path": "/x"}) == 200
with urllib.request.urlopen(base + "/card.webp") as r:
    assert r.read() == WEBP
srv.shutdown()
print("screensaver: all tests passed")
