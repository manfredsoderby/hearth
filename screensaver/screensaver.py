"""Screensaver photos: one Unsplash collection, read once a day, served to the Hearth TV app.

Standard library only. HTTP on port 8098 (home network + Home Assistant ingress):
  /             the screensaver page (the TV app opens it after 5 min without a key press)
  /photos.json  public photo list + display settings (no key, no download links)
  /credits      status and photo credits with working links (the sidebar page)
  /status.json  status only
  /nowplaying.json  what plays now on the chosen media players (no token, no Home Assistant addresses)
  /art/<id>     the cover of what plays now, fetched from Home Assistant by this app
  /card.webp    the now-playing card art (stored on the hub in /data, never in the repo); the sidebar page uploads it

Unsplash API rules followed (help.unsplash.com, API guidelines, read 10 Dec 2026):
  - The Access Key stays on the hub (app option, password field). It is never sent to a page or logged.
  - Images are hotlinked from the urls the API returns; the ixid tag is kept.
  - Each photo gets ONE download ping when it joins the set (like "set as background"), never again.
  - Credit on screen: "Photo by <name> on Unsplash", links carry utm_source=hearth&utm_medium=referral.
  - Demo limit is 50 API requests per hour: this app never makes more than REQUEST_BUDGET per hour.
"""
import hashlib
import hmac
import ipaddress
import json
import secrets
import math
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API = "https://api.unsplash.com"
UTM = "utm_source=hearth&utm_medium=referral"
PER_PAGE = 30
REQUEST_BUDGET = 40          # per rolling hour, under the demo limit of 50
PING_EVERY = 120             # seconds between download pings (30 new photos = 1 hour)
RETRY_AFTER_ERROR = 3600     # seconds before a failed refresh is tried again
MAX_BYTES = 3_000_000
DATA = os.environ.get("SCREENSAVER_DATA", "/data")
# The Allegra page holds M's watercolour art, so it is NOT in this public repo: M puts it in the hub's share folder.
ALLEGRA_PAGE = os.environ.get("SCREENSAVER_ALLEGRA", "/share/hearth-tv/allegra.html")
WWW = os.environ.get("SCREENSAVER_WWW", os.path.join(os.path.dirname(os.path.abspath(__file__)), "www"))


def read_options(path=os.path.join(DATA, "options.json")):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def parse_collection(value):
    """A collection link or a bare id -> id, or '' when it does not fit."""
    value = (value or "").strip()
    m = re.search(r"unsplash\.com/collections/([A-Za-z0-9_-]+)", value)
    if m:
        return m.group(1)
    return value if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value) else ""


def with_utm(url):
    if not url:
        return ""
    return url + ("&" if "?" in url else "?") + UTM


def image_url(raw, fit):
    """Unsplash's own resize/crop parameters on the raw url (keeps ixid). 1080p: the TV page runs at 1920x1080."""
    if fit == "fit":
        extra = "w=1920&h=1080&fit=max&q=75&auto=format"
    else:
        extra = "w=1920&h=1080&fit=crop&q=75&auto=format"
    return raw + ("&" if "?" in raw else "?") + extra


def to_entry(p, fit):
    """API photo object -> our entry, or None if it must be left out."""
    if not isinstance(p, dict):
        return None
    if p.get("premium") or p.get("plus"):          # Unsplash+ has a different licence
        return None
    try:
        w, h = int(p.get("width") or 0), int(p.get("height") or 0)
    except (TypeError, ValueError):
        return None
    if w <= h:                                      # landscape only (fill would cut portraits badly)
        return None
    urls, user, links = p.get("urls") or {}, p.get("user") or {}, p.get("links") or {}
    raw = urls.get("raw") or ""
    if not raw.startswith("https://images.unsplash.com/") or "ixid=" not in raw:
        return None
    name = (user.get("name") or user.get("username") or "").strip()
    profile = (user.get("links") or {}).get("html") or ""
    if not name or not profile.startswith("https://unsplash.com/"):
        return None
    return {
        "id": str(p.get("id") or ""),
        "src": image_url(raw, fit),
        "name": name[:80],
        "profile": with_utm(profile),
        "link": with_utm(links.get("html") or ""),
        "color": p.get("color") if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(p.get("color") or "")) else "#000000",
        "alt": (p.get("alt_description") or "")[:200],
        "_ping": links.get("download_location") or "",
    }


class RateBudget:
    def __init__(self, per_hour=REQUEST_BUDGET, now=time.time):
        self.per_hour, self.now, self.times = per_hour, now, deque()

    def take(self):
        t = self.now()
        while self.times and t - self.times[0] > 3600:
            self.times.popleft()
        if len(self.times) >= self.per_hour:
            return False
        self.times.append(t)
        return True


TIMERS_URL = os.environ.get("SCREENSAVER_TIMERS", "http://local-timers:8099/api/timers")
SPOTIFY_URI = re.compile(r"^spotify:(track|episode|album|playlist|show|artist):([A-Za-z0-9]{10,40})$")
CARD_MAX = 4_000_000
ART_MAX = 2_000_000


def spotify_link(content_id):
    """spotify:track:ID -> https://open.spotify.com/track/ID (the TV app hands it to the Spotify app)."""
    m = SPOTIFY_URI.match(str(content_id or ""))
    return f"https://open.spotify.com/{m.group(1)}/{m.group(2)}" if m else ""


def image_type(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return ""


class HomeAssistant:
    """Reads Home Assistant through the Supervisor (token from the environment, stays in this app). Tests replace it."""

    def __init__(self, token, base="http://supervisor/core", timeout=5):
        self._token, self.base, self.timeout = token, base, timeout

    def get(self, path, limit=200_000):
        req = urllib.request.Request(self.base + path, headers={"Authorization": "Bearer " + self._token})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = r.read(limit + 1)
            if len(body) > limit:
                raise ValueError("answer larger than limit")
            return body, r.headers.get("Content-Type", "")


    def post(self, path, data, limit=200_000):
        req = urllib.request.Request(self.base + path, data=json.dumps(data).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + self._token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = r.read(limit + 1)
            if len(body) > limit:
                raise ValueError("answer larger than limit")
            return body, r.headers.get("Content-Type", "")


class NowPlaying:
    """What plays now, from a short list of media players. Only plain fields leave this class."""

    def __init__(self, ha, players, now=time.time):
        self.ha, self.players, self.now = ha, [p for p in players or [] if str(p).startswith("media_player.")], now
        self.lock = threading.Lock()
        self.current = {"state": "idle"}
        self.art_key, self.art, self.art_type = "", b"", ""
        self.error = ""

    def poll(self):
        best = None
        for eid in self.players:
            try:
                body, _ = self.ha.get("/api/states/" + eid)
                st = json.loads(body)
            except Exception as e:
                self.error = f"{eid}: {type(e).__name__}"
                continue
            if st.get("state") in ("playing", "paused") and (best is None or (best["state"] != "playing" and st["state"] == "playing")):
                best = st
        if best is None:
            with self.lock:
                self.current = {"state": "idle"}
            return
        self.error = ""
        a = best.get("attributes") or {}
        pic = a.get("entity_picture") or ""
        key = hashlib.sha256(pic.encode()).hexdigest()[:16] if pic else ""
        if key and key != self.art_key:
            try:
                data, ctype = self.ha.get(pic if pic.startswith("/") else "/" + pic, limit=ART_MAX)
                kind = image_type(data)
                if kind:
                    self.art_key, self.art, self.art_type = key, data, kind
            except Exception as e:
                self.error = f"cover: {type(e).__name__}"
        link = spotify_link(a.get("media_content_id"))
        spotify = bool(link) or best.get("entity_id", "").startswith("media_player.spotify")

        def num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        pos, dur = num(a.get("media_position")), num(a.get("media_duration"))
        upd = a.get("media_position_updated_at")
        if pos is not None and upd and best["state"] == "playing":
            try:
                from datetime import datetime
                age = self.now() - datetime.fromisoformat(str(upd)).timestamp()
                if 0 <= age < 24 * 3600:
                    pos += age
            except ValueError:
                pass
        if pos is not None and dur:
            pos = max(0.0, min(pos, dur))
        with self.lock:
            self.current = {
                "state": best["state"],
                "title": str(a.get("media_title") or "")[:300],
                "artist": str(a.get("media_artist") or a.get("media_album_artist") or "")[:300],
                "album": str(a.get("media_album_name") or "")[:300],
                "series": str(a.get("media_series_title") or "")[:300],
                "kind": str(a.get("media_content_type") or "")[:20],
                "position": pos,
                "duration": dur,
                "at": self.now(),
                "spotify": spotify,
                "link": link if spotify else "",
                "art": ("art/" + self.art_key) if key and key == self.art_key else "",
            }

    def view(self):
        with self.lock:
            d = dict(self.current)
        if d.get("at"):
            d["age"] = round(max(0.0, self.now() - d["at"]), 2)   # seconds since "position" was worked out: the page adds it
        return d

    def cover(self, key):
        with self.lock:
            return (self.art, self.art_type) if key and key == self.art_key else (b"", "")


class NightLevel:
    """How dark the TV should be, 0 (day) to 1 (night), from the sun entity in Home Assistant (sunset and sunrise at the hub's location).
    Eases through twilight: sun 2 degrees above the horizon = day, 6 below = night. If the sun entity cannot be read,
    fixed hours are used (night 21:00 to 07:00, hub time zone)."""

    def __init__(self, ha, entity="sun.sun", now=time.time, fallback=(21, 7)):
        self.ha, self.entity, self.now, self.fallback = ha, entity or "sun.sun", now, fallback
        self.tz, self.value, self.at, self.source = None, 0.0, 0.0, "none"

    @staticmethod
    def from_elevation(e):
        return max(0.0, min(1.0, (2.0 - e) / 8.0))

    def _fallback(self):
        from datetime import datetime
        try:
            from zoneinfo import ZoneInfo
            h = datetime.fromtimestamp(self.now(), ZoneInfo(self.tz or "UTC")).hour
        except Exception:
            h = datetime.utcfromtimestamp(self.now()).hour
        a, b = self.fallback
        return 1.0 if (h >= a or h < b) else 0.0

    def poll(self):
        try:
            if self.tz is None:
                cfg, _ = self.ha.get("/api/config")
                self.tz = json.loads(cfg).get("time_zone") or ""
        except Exception:
            pass
        try:
            body, _ = self.ha.get("/api/states/" + self.entity)
            st = json.loads(body)
            elev = (st.get("attributes") or {}).get("elevation")
            if elev is not None:
                self.value, self.source = self.from_elevation(float(elev)), "sun"
            elif st.get("state") in ("above_horizon", "below_horizon"):
                self.value, self.source = (1.0 if st["state"] == "below_horizon" else 0.0), "sun"
            else:
                raise ValueError("no sun data")
        except Exception:
            self.value, self.source = self._fallback(), "hours"
        self.at = self.now()

    def level(self):
        return round(self.value, 3)


class EventBus:
    """One-off moments for the Allegra page (confused, sorry, delight ...). Sources: the feed's own derivations and the
    POST /event door (Home Assistant automations). Each name has a default length, a cap and a minimum gap, so the
    rare ones stay rare even if something calls them often. Only plain words and numbers leave this class."""

    #        name      default max  min_gap_s
    SPEC = {"confuse": (4, 10, 2), "sorry": (8, 15, 5), "delight": (3, 6, 600),
            "forget": (9, 20, 30), "gust": (6, 10, 10800), "done": (0, 0, 2)}

    def __init__(self, now=time.time):
        self.now = now
        self.seq = int(now())          # keeps growing across restarts
        self.items, self.last = deque(maxlen=20), {}
        self.lock = threading.Lock()

    def emit(self, name, sec=None):
        spec = self.SPEC.get(name)
        if not spec:
            return False
        t = self.now()
        with self.lock:
            if t - self.last.get(name, -1e12) < spec[2]:
                return False
            self.last[name] = t
            try:
                n = float(sec) if sec is not None else spec[0]
            except (TypeError, ValueError):
                n = spec[0]
            n = 0 if spec[1] == 0 else max(1, min(spec[1], round(n)))
            self.seq += 1
            self.items.append({"seq": self.seq, "name": name, "sec": n, "t": t})
            return True

    def view(self):
        t = self.now()
        with self.lock:
            return [{"seq": e["seq"], "name": e["name"], "sec": e["sec"], "ago": round(t - e["t"], 1)}
                    for e in self.items if t - e["t"] < 120]


class AllegraFeed:
    """Plain states of the voice satellite, mute switch, alarm flag and music player, for the TV home page.
    Polls Home Assistant once a second, but only while the TV page asked in the last 15 s (idle hub = no calls).
    Only the four state words leave this class: no token, no addresses."""

    DEFAULTS = {
        "sat": "assist_satellite.home_assistant_voice_0ad65f_assist_satellite",
        "mute": "switch.home_assistant_voice_0ad65f_mute",
        "alarm": "input_boolean.alarm_ringing",
    }
    # Music pose rule (M, 15 Dec): the TV is on AND something plays at home. The voice satellite's own player is left out (it speaks replies).
    TV = "media_player.tv_2"
    MUSIC_PLAYERS = ["media_player.on_the_go_speaker", "media_player.on_the_go_speaker_2", "media_player.spotify_gorillagod56",
                     "media_player.nestv_jam", "media_player.nestv_jam_2", "media_player.home", "media_player.home_2", "media_player.tv_2"]
    ACTIVE_FOR = 15
    ALARMS = "todo.alarms"   # alarms and timers-by-alarm live here (voice notes, 7 Dec)

    GUST_EVERY = 600           # on average one try per 10 minutes of watched calm (and never within the bus gap of 3 h)

    def __init__(self, ha, entities=None, now=time.time, night=None, bus=None, rng=random.random, tv=None, players=None, timers_url=None, fetch=None):
        self.ha, self.now, self.night = ha, now, night
        self.bus, self.rng = bus or EventBus(now), rng
        self._resp_since = None
        # Named/quick timers live in the Timers app (not in todo.alarms): read its list, keep a finished one on screen for RING_FOR seconds.
        self.timers_url = TIMERS_URL if timers_url is None else timers_url
        self.fetch = fetch or self._fetch_json
        self.todo_timers, self.app_timers, self.finished, self.app_seen, self.app_at = None, [], {}, {}, 0.0
        self.tv = tv if isinstance(tv, str) and tv.startswith("media_player.") else self.TV
        self.players = [p for p in (players or self.MUSIC_PLAYERS) if isinstance(p, str) and p.startswith("media_player.")]
        self.entities = dict(self.DEFAULTS)
        for k, v in (entities or {}).items():
            if k in self.entities and isinstance(v, str) and "." in v:
                self.entities[k] = v.strip()
        self.lock = threading.Lock()
        self.state = {k: None for k in self.entities}
        self.timers, self.tz, self.asked, self.timers_at = None, None, 0.0, 0.0
        self.reply, self.reply_at, self.reply_seq = "", 0.0, 0

    RING_FOR = 60

    @staticmethod
    def _fetch_json(url):
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "HearthScreensaver"}), timeout=2) as r:
            return json.loads(r.read(100_000))

    def _poll_app(self):
        """Running timers from the Timers app: [{name, seconds_left}] -> {label: "Timer <name>", due}. A timer that disappears at its
        due time has finished (it rings); one that disappears early was cancelled."""
        t = self.now()
        if not self.timers_url or t - self.app_at < 2:
            return
        self.app_at = t
        try:
            running = self.fetch(self.timers_url).get("running") or []
            cur = {}
            for r in running:
                name = str(r.get("name") or "")[:30]
                due = t + float(r.get("seconds_left"))
                old = self.app_seen.get(name)
                cur[name] = old if old is not None and abs(old - due) < 3 else due     # steady due time, no jitter
        except Exception:
            self.app_timers = []
            return
        for name, due in self.app_seen.items():
            if name not in cur and abs(due - t) <= 6:
                self.finished[name] = due
        self.app_seen = cur
        self.finished = {n: d for n, d in self.finished.items() if t - d < self.RING_FOR}
        self.app_timers = [{"label": ("Timer " + n).strip(), "due": d} for n, d in {**self.finished, **cur}.items()]

    REPLY_TTL = 30          # seconds a spoken reply stays on the TV

    def set_reply(self, text):
        """What Allegra just said, for the TV to show under her. Plain text only, short, gone after REPLY_TTL."""
        text = " ".join(str(text or "").split())[:300]
        with self.lock:
            if text and text == self.reply and self.now() - self.reply_at < 3:
                return True                  # the same words from two sources: show once
            self.reply, self.reply_at = text, self.now()
            self.reply_seq += 1
        return bool(text)

    def wanted(self):
        return self.now() - self.asked < self.ACTIVE_FOR

    def poll(self):
        got = {}
        for k, eid in self.entities.items():
            try:
                body, _ = self.ha.get("/api/states/" + eid)
                got[k] = str(json.loads(body).get("state"))[:30]
            except Exception:
                got[k] = None
        got["music"] = self._music()
        self._poll_app()
        timers = self.todo_timers
        if self.now() - self.timers_at >= 5:   # the list changes rarely: every 5 s is plenty
            self.timers_at = self.now()
            try:
                if self.tz is None:
                    cfg, _ = self.ha.get("/api/config")
                    self.tz = json.loads(cfg).get("time_zone") or ""
                body, _ = self.ha.post("/api/services/todo/get_items?return_response",
                                       {"entity_id": self.ALARMS, "status": "needs_action"})
                items = ((json.loads(body).get("service_response") or {}).get(self.ALARMS) or {}).get("items") or []
                timers = sorted((t for t in (self._item(i) for i in items) if t), key=lambda t: t["due"])[:4]
            except Exception:
                timers = None
        with self.lock:
            self.state = got
            self.todo_timers = timers
            self.timers = sorted((timers or []) + self.app_timers, key=lambda x: x["due"])[:4] if (timers is not None or self.app_timers) else None
        self._derive(got)

    def _state(self, eid):
        try:
            body, _ = self.ha.get("/api/states/" + eid)
            return str(json.loads(body).get("state"))
        except Exception:
            return None

    # Always checked on top of the app option (the option only ever added to the built-in list): the Music Assistant players and the
    # voice satellite's speaker. These also carry spoken replies and video, so they count only when they play MUSIC.
    EXTRA_PLAYERS = ["media_player.home_assistant_voice_0ad65f", "media_player.home_assistant_voice_0ad65f_media_player", "media_player.tv_3"]
    MUSIC_TYPES = ("music", "track", "playlist", "album", "artist", "podcast", "episode")

    def _music_playing(self, eid):
        try:
            body, _ = self.ha.get("/api/states/" + eid)
            st = json.loads(body)
        except Exception:
            return False
        if st.get("state") != "playing":
            return False
        a = st.get("attributes") or {}
        kind = str(a.get("media_content_type") or "").lower()
        if eid == self.tv or a.get("device_class") == "tv":
            return kind not in ("video", "movie", "tvshow", "tv_show", "channel", "app")   # the TV's own Spotify counts; a film does not
        if eid not in self.EXTRA_PLAYERS:
            return True
        app = (str(a.get("app_name") or "") + " " + str(a.get("source") or "")).lower()
        return kind in self.MUSIC_TYPES or any(w in app for w in ("spotify", "music", "jam"))

    def _music(self):
        """'playing' only if the TV is on and any listed player plays music; else 'idle'. None if the TV state cannot be read."""
        tv = self._state(self.tv)
        if tv is None:
            return None
        if tv in ("off", "unavailable", "unknown"):
            return "idle"
        names = list(dict.fromkeys(list(self.players) + self.EXTRA_PLAYERS))
        return "playing" if any(self._music_playing(p) for p in names) else "idle"

    def _derive(self, got):
        """Moments the feed can tell by itself. Anything it cannot tell is left to POST /event."""
        t, sat = self.now(), got.get("sat")
        if sat == "responding":
            if self._resp_since is None:
                self._resp_since = t
        elif self._resp_since is not None:
            short = t - self._resp_since <= 2.5
            self._resp_since = None
            if short and got.get("alarm") != "on" and got.get("mute") != "on":
                self.bus.emit("done")             # a short spoken reply (the "Done" of timed lights and on/off)
        calm = sat == "idle" and got.get("music") != "playing" and got.get("mute") != "on" and got.get("alarm") != "on"
        night = self.night.level() if self.night else 0.0
        if calm and night < 0.5 and self.rng() < 1.0 / self.GUST_EVERY:
            self.bus.emit("gust")                 # rare, cute: the bus allows one per 3 hours at most

    def _item(self, i):
        """One pending alarm/timer as {label, due (epoch seconds)}; anything without a readable due time is skipped."""
        due = i.get("due")
        if not due:
            return None
        try:
            from datetime import datetime
            d = datetime.fromisoformat(str(due))
            if d.tzinfo is None:
                from zoneinfo import ZoneInfo
                d = d.replace(tzinfo=ZoneInfo(self.tz or "UTC"))
            ts = d.timestamp()
        except Exception:
            return None
        if ts < self.now() - 180 or ts > self.now() + 48 * 3600:
            return None
        return {"label": str(i.get("summary") or "")[:40], "due": ts}

    def view(self):
        self.asked = self.now()
        with self.lock:
            v = dict(self.state, timers=self.timers or [], night=self.night.level() if self.night else 0.0, at=self.now(),
                     events=self.bus.view())
            age = self.now() - self.reply_at
            if self.reply and age < self.REPLY_TTL:
                v["reply"] = {"seq": self.reply_seq, "text": self.reply, "ago": round(age, 1)}
            return v


class MiniWebSocket:
    """Just enough WebSocket (RFC 6455) for Home Assistant's websocket API, standard library only: one connection, one call at a time.
    Text frames only; pings are answered; server messages that are not the answer to our call are skipped."""

    def __init__(self, host="supervisor", port=80, path="/core/websocket", timeout=5):
        self.host, self.port, self.path, self.timeout, self.sock, self.nid = host, port, path, timeout, None, 0

    def open(self):
        import base64, socket
        self.close()
        self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {self.path} HTTP/1.1\r\nHost: {self.host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise OSError("closed during handshake")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise OSError("websocket refused")

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise OSError("connection closed")
            buf += chunk
        return buf

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, "big") if n < 65536 else bytes([0x80 | 127]) + n.to_bytes(8, "big"))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """Next text message as a dict (pings answered, other frames skipped)."""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = int.from_bytes(self._read(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read(8), "big")
            if n > 4_000_000:
                raise OSError("frame too large")
            payload = self._read(n)
            op = b1 & 0x0F
            if op == 0x9:       # ping -> pong (masked, as clients must)
                mask = os.urandom(4)
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
            elif op == 0x8:
                raise OSError("server closed")
            elif op in (0x1, 0x0):
                return json.loads(payload.decode("utf-8", "replace"))

    def connect(self, token):
        self.open()
        if self.recv().get("type") != "auth_required":
            raise OSError("unexpected greeting")
        self.send({"type": "auth", "access_token": token})
        if self.recv().get("type") != "auth_ok":
            raise OSError("auth refused")

    def call(self, payload):
        self.nid += 1
        self.send(dict(payload, id=self.nid))
        while True:
            m = self.recv()
            if m.get("id") == self.nid and m.get("type") == "result":
                if not m.get("success"):
                    raise OSError("call failed: " + str((m.get("error") or {}).get("code")))
                return m.get("result")


CONFUSED = re.compile(r"didn'?t (quite )?(catch|understand|get)|did not (quite )?(catch|understand)|couldn'?t (quite )?(catch|understand)|not sure what you mean|say that again|could you repeat", re.I)
SORRY = re.compile(r"^\W*(i'?m )?sorry\b|\bi (can'?t|cannot|couldn'?t|am unable to|'m unable to)\b|\bnot able to\b", re.I)
THANKS = re.compile(r"\b(thanks|thank you|well done|good job|great job|nice one|you'?re the best|brilliant|awesome)\b", re.I)


class SpokenReader:
    """Everything Allegra says, from Home Assistant's Assist pipeline debug runs (the conversation answer of each run: local
    replies like "Done" and Claude's answers alike). Also spots moments: a reply that says she did not catch it (confused), that she
    cannot do it (sorry), and a request that thanks her (delight; the request text is only matched here, never stored or served).
    A new run is read once its answer exists. The first read only marks what is already there, so a restart never replays old answers."""

    def __init__(self, token, bus=None, ws=None):
        self.token, self.bus = token, bus
        self.ws = ws or MiniWebSocket()
        self.pipeline, self.seen, self.ok, self.last_try = None, None, False, 0.0

    def _ensure(self):
        if self.ws.sock is None:
            self.ws.connect(self.token)
            lst = self.ws.call({"type": "assist_pipeline/pipeline/list"})
            self.pipeline = lst.get("preferred_pipeline") or ((lst.get("pipelines") or [{}])[0].get("id"))

    def poll(self, now=time.time):
        """-> reply text of a new run, or None. Never raises; self.ok says whether the websocket works."""
        try:
            self._ensure()
            runs = self.ws.call({"type": "assist_pipeline/pipeline_debug/list", "pipeline_id": self.pipeline}).get("pipeline_runs") or []
            ids = [r.get("pipeline_run_id") for r in runs]
            self.ok = True
            if self.seen is None:
                self.seen = set(ids)
                return None
            fresh = [i for i in ids if i not in self.seen]
            self.seen.update(fresh[:-1])           # several new at once: only the newest is spoken, older ones are never replayed
            for rid in fresh[-1:]:
                ev = (self.ws.call({"type": "assist_pipeline/pipeline_debug/get", "pipeline_id": self.pipeline, "pipeline_run_id": rid}) or {}).get("events") or []
                end = next((e for e in ev if e.get("type") == "intent-end"), None)
                err = next((e for e in ev if e.get("type") == "error"), None)
                if not end and not err:
                    continue                      # still running: look again next time
                self.seen.add(rid)
                start = next((e for e in ev if e.get("type") == "intent-start"), None)
                heard = str(((start or {}).get("data") or {}).get("intent_input") or "")
                speech = ""
                if end:
                    out = ((end.get("data") or {}).get("intent_output") or {}).get("response") or {}
                    speech = str((((out.get("speech") or {}).get("plain")) or {}).get("speech") or "").strip()
                self._moments(heard, speech)
                return speech or None
            self.seen &= set(ids) | set()         # forget runs HA no longer lists
        except Exception:
            self.ok = False
            self.ws.close()
        return None

    def _moments(self, heard, speech):
        if not self.bus:
            return
        if THANKS.search(heard):
            self.bus.emit("delight")
        if CONFUSED.search(speech):
            self.bus.emit("confuse")
        elif SORRY.search(speech):
            self.bus.emit("sorry")


class PhraseReader:
    """What Allegra just answered, read from the Phrasebook's day file on the hub share (requests that went to Claude: real sentences,
    not the short local "Done"). Read-only; only the reply text leaves, never the request, names or ids. A line counts only if the file
    changed in the last FRESH seconds, so a restart never replays old answers."""
    FRESH = 25

    def __init__(self, folder=None, now=time.time):
        self.folder = folder or os.environ.get("SCREENSAVER_PHRASES", "/share/phrasebook-hub")
        self.now, self.seen = now, None

    def poll(self):
        try:
            from datetime import datetime
            path = os.path.join(self.folder, f"requests-{datetime.fromtimestamp(self.now()):%Y-%m-%d}.jsonl")
            st = os.stat(path)
            key = (st.st_size, int(st.st_mtime))
            if key == self.seen:
                return None
            first, self.seen = self.seen is None, key
            if self.now() - st.st_mtime > self.FRESH:
                return None
            with open(path, "rb") as f:
                f.seek(max(0, st.st_size - 20000))
                lines = f.read().decode("utf-8", "replace").splitlines()
            last = next((l for l in reversed(lines) if l.strip()), "")
            try:
                reply = json.loads(last).get("reply")   # only the newest line; a half-written one waits for the next change
            except (ValueError, AttributeError):
                return None
            if isinstance(reply, str) and reply.strip():
                return reply.strip()
        except (OSError, ValueError):
            pass
        return None


class HomeStats:
    """Real readings from Home Assistant for the Home stats panel: temperature, humidity, CO2 and particles only, with the time of
    the last change. Nothing invented: no sensors = an empty list. Polled at most every 30 s and only while the TV page asks."""
    CLASSES = {"temperature": "Temperature", "humidity": "Humidity", "carbon_dioxide": "CO2", "pm25": "Particles PM2.5",
               "pm10": "Particles PM10", "aqi": "Air quality"}
    EVERY = 30

    def __init__(self, ha, now=time.time):
        self.ha, self.now, self.at, self.rows, self.asked = ha, now, 0.0, [], 0.0
        self.lock = threading.Lock()

    def wanted(self):
        return self.now() - self.asked < 60

    def poll(self):
        if self.now() - self.at < self.EVERY:
            return
        self.at = self.now()
        body, _ = self.ha.get("/api/states", limit=3_000_000)
        rows = []
        for st in json.loads(body):
            a = st.get("attributes") or {}
            eid = str(st.get("entity_id", ""))
            cls = a.get("device_class")
            if not eid.startswith("sensor.") or cls not in self.CLASSES or st.get("state") in ("unavailable", "unknown", "", None):
                continue
            try:
                value = round(float(st["state"]), 1)
            except (TypeError, ValueError):
                continue
            name = re.sub(r"\s*(temperature|humidity|carbon dioxide|co2|pm2\.5|pm10)\s*$", "", str(a.get("friendly_name") or eid), flags=re.I).strip() or str(a.get("friendly_name") or eid)
            try:
                from datetime import datetime
                since = datetime.fromisoformat(str(st.get("last_changed"))).timestamp()
            except ValueError:
                since = self.at
            rows.append({"kind": self.CLASSES[cls], "name": name[:40], "value": value, "unit": str(a.get("unit_of_measurement") or "")[:8], "at": since})
        order = list(self.CLASSES.values())
        rows.sort(key=lambda r: (order.index(r["kind"]), r["name"]))
        with self.lock:
            self.rows = rows[:16]

    def view(self):
        self.asked = self.now()
        with self.lock:
            return {"rows": list(self.rows), "at": self.at}


class HomeMenus:
    """The category menus of the TV home page (Lights, Air, Clock, Lists, Today). Reads a fixed set of entities when the page asks,
    and may switch only the listed lamps and the purifier. The Home Assistant token stays in this app.

    Nothing can be switched and the shopping list and alarms are not read unless the asking page is a paired TV."""
    LIGHTS = ("light.wiz_tunable_white_482464", "light.wiz_tunable_white_3c46c2", "light.corridor", "light.bedroom_ceiling_lamp")
    PURIFIER, WEATHER, NEWS = "fan.living_room_air_purifier", "weather.smhi", "sensor.allegra_news"
    SHOPPING, ALARMS = "todo.shopping_list", "todo.alarms"
    SENSORS = (("sensor.living_room_air_purifier_pm2_5", "Particles PM2.5"), ("sensor.living_room_air_purifier_filter_remaining", "Filter left"))

    def __init__(self, ha, now=time.time):
        self.ha, self.now, self.forecast, self.forecast_at = ha, now, [], 0.0

    def _state(self, eid):
        try:
            body, _ = self.ha.get("/api/states/" + eid)
            return json.loads(body)
        except Exception:
            return {"state": "unavailable", "attributes": {}}

    def _service(self, domain, service, data, response=False):
        body, _ = self.ha.post(f"/api/services/{domain}/{service}" + ("?return_response" if response else ""), data)
        return json.loads(body) if response else None

    def _todo(self, eid):
        try:
            res = self._service("todo", "get_items", {"entity_id": eid, "status": ["needs_action"]}, response=True)
            items = res["service_response"][eid]["items"]
            return [str(i.get("summary") or "")[:60] for i in items]
        except Exception:
            return None

    def _days(self):
        if self.now() - self.forecast_at >= 600:
            try:
                res = self._service("weather", "get_forecasts", {"entity_id": self.WEATHER, "type": "daily"}, response=True)
                self.forecast = [{k: d.get(k) for k in ("datetime", "condition", "temperature", "templow")}
                                 for d in res["service_response"][self.WEATHER]["forecast"][:4]]
                self.forecast_at = self.now()
            except Exception:
                pass
        return self.forecast

    def view(self, menu, control=False):
        if menu == "lights":
            out = []
            for eid in self.LIGHTS:
                s = self._state(eid)
                name = re.sub(r" (ceiling )?lamps?$", "", str((s.get("attributes") or {}).get("friendly_name") or eid), flags=re.I)
                out.append({"entity": eid, "name": name[:30], "state": s.get("state")})
            return {"lights": out, "locked": not control}
        if menu == "air":
            f = self._state(self.PURIFIER)
            a = f.get("attributes") or {}
            readings = []
            for eid, label in self.SENSORS:
                s = self._state(eid)
                if s.get("state") not in ("unavailable", "unknown", None):
                    readings.append({"name": label, "value": s["state"], "unit": str((s.get("attributes") or {}).get("unit_of_measurement") or "")[:8]})
            return {"purifier": {"state": f.get("state"), "mode": a.get("preset_mode"), "modes": list(a.get("preset_modes") or [])[:5]}, "readings": readings, "locked": not control}
        if menu == "clock":
            return {"alarms": self._todo(self.ALARMS)} if control else {"locked": True}
        if menu == "lists":
            return {"shopping": self._todo(self.SHOPPING)} if control else {"locked": True}
        if menu == "today":
            w, news = self._state(self.WEATHER), self._state(self.NEWS).get("attributes") or {}
            return {"weather": {"state": w.get("state"), "temperature": (w.get("attributes") or {}).get("temperature")}, "days": self._days(),
                    "news": [str(news[k])[:220] for k in ("sweden", "alerts", "police") if news.get(k)]}
        raise ValueError("unknown menu")

    def act(self, body, control=False):
        if not control:
            raise PermissionError("switching is off")
        action, eid = body.get("action"), body.get("entity")
        if action == "light" and eid in self.LIGHTS:
            self._service("light", "toggle", {"entity_id": eid})
        elif action == "lights_off":
            self._service("light", "turn_off", {"entity_id": list(self.LIGHTS)})
        elif action == "purifier":
            self._service("fan", "toggle", {"entity_id": self.PURIFIER})
        elif action == "purifier_mode" and body.get("mode") in ((self._state(self.PURIFIER).get("attributes") or {}).get("preset_modes") or []):
            self._service("fan", "set_preset_mode", {"entity_id": self.PURIFIER, "preset_mode": body["mode"]})
        else:
            raise ValueError("not allowed")


INGRESS_PROXY = "172.30.32.2"      # Home Assistant's ingress always calls from here; a header can be faked, this address cannot


class TvPairing:
    """One-time pairing of the TV page. The page asks for a key and shows a short code; the code is typed in the app's page inside
    Home Assistant (signed in). Only a hash of the key is kept. Until then the page gets no switching, lists, reply or timers."""
    def __init__(self, data_dir, now=time.time):
        self.path, self.now = os.path.join(data_dir, "tv-keys.json"), now
        self.pending, self.lock = {}, threading.Lock()          # asking address -> (code, key hash, expires)
        try:
            with open(self.path) as f:
                self.keys = list(json.load(f))
        except (OSError, ValueError):
            self.keys = []

    @staticmethod
    def _hash(key):
        return hashlib.sha256(key.encode()).hexdigest()

    def paired(self, key):
        return bool(key) and self._hash(key) in self.keys

    def start(self, address):
        with self.lock:
            self.pending = {a: v for a, v in self.pending.items() if v[2] > self.now()}
            if address not in self.pending and len(self.pending) >= 20:
                raise ValueError("too many")
            key, code = secrets.token_urlsafe(32), f"{secrets.randbelow(10000):04d}"
            while any(v[0] == code for v in self.pending.values()):
                code = f"{secrets.randbelow(10000):04d}"
            self.pending[address] = (code, self._hash(key), self.now() + 600)
            return {"key": key, "code": code}

    def confirm(self, code):
        with self.lock:
            for a, (c, h, until) in list(self.pending.items()):
                if c == code and until > self.now():
                    del self.pending[a]
                    self.keys = (self.keys + [h])[-3:]
                    with open(self.path + ".tmp", "w") as f:
                        json.dump(self.keys, f)
                    os.replace(self.path + ".tmp", self.path)
                    return True
            return False


PAIR_BOX = """<div style="font:16px system-ui;margin:0 0 2em;max-width:36em"><h3>Pair the TV</h3>
<p>On the TV home screen, press the cog. Type the four digits it shows.</p>
<form id="pf"><input id="pc" inputmode="numeric" maxlength="4" size="6" style="font-size:24px"> <button style="font-size:18px">Pair</button></form><p id="pm"></p></div>
<script>document.getElementById("pf").onsubmit=function(e){e.preventDefault();
fetch("pair/confirm",{method:"POST",body:document.getElementById("pc").value}).then(function(r){return r.text()}).then(function(t){document.getElementById("pm").textContent=t})}</script>"""


def home_network_host(host):
    """The Host header of a request made to the hub by address or .local name. Anything else (a web site's own name pointed at the
    hub) is refused, so a page open in a browser elsewhere cannot use the menus."""
    name = re.sub(r":\d+$", "", host or "").strip("[]").lower()
    if name == "localhost" or name.endswith(".local"):
        return True
    try:
        return ipaddress.ip_address(name).is_private
    except ValueError:
        return False


class Unsplash:
    """Real network access. Tests replace it. The key goes in a header, never in a url."""

    def __init__(self, key, timeout=10):
        self._key = key
        self.timeout = timeout
        self.remaining = None

    def get(self, url):
        if not url.startswith(API + "/"):
            raise ValueError("only api.unsplash.com")
        req = urllib.request.Request(url, headers={
            "Authorization": "Client-ID " + self._key,
            "Accept-Version": "v1",
            "User-Agent": "HearthScreensaver/0.1",
        })
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                self.remaining = r.headers.get("X-Ratelimit-Remaining", self.remaining)
                body = r.read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES:
                    raise ValueError("answer larger than limit")
                return r.status, body
        except urllib.error.HTTPError as e:
            self.remaining = e.headers.get("X-Ratelimit-Remaining", self.remaining) if e.headers else self.remaining
            return e.code, b""


class Library:
    def __init__(self, client, collection, opts, data_dir=DATA, now=time.time, budget=None):
        self.client, self.collection, self.now, self.data_dir = client, collection, now, data_dir
        self.fit = opts.get("fit", "fill")
        self.max_photos = int(opts.get("max_photos", 60))
        self.refresh = int(opts.get("refresh_hours", 24)) * 3600
        self.settings = {
            "seconds": int(opts.get("seconds_per_photo", 60)),
            "fade": int(opts.get("fade_seconds", 3)),
            "fit": self.fit,
        }
        self.budget = budget or RateBudget(now=now)   # the day and night sets share one budget (one key, one limit)
        self.lock = threading.Lock()
        self.photos, self.pinged, self.queue = [], set(), deque()
        self.last_try = self.last_ok = 0.0
        self.last_ping = 0.0
        self.error = ""
        self._load()

    # ---- disk (small json, survives restarts) ----
    def _path(self, name):
        return os.path.join(self.data_dir, name)

    def _load(self):
        try:
            with open(self._path("photos.json")) as f:
                d = json.load(f)
            if d.get("collection") == self.collection and d.get("fit") == self.fit:
                self.photos = [p for p in d.get("photos", []) if isinstance(p, dict) and p.get("src")]
                self.last_ok = self.last_try = float(d.get("fetched", 0))
        except (OSError, ValueError, TypeError):
            pass
        try:
            with open(self._path("pinged.json")) as f:
                self.pinged = set(json.load(f))
        except (OSError, ValueError, TypeError):
            pass
        self.queue.extend(p["id"] for p in self.photos if p.get("_ping") and p["id"] not in self.pinged)

    def _save(self):
        try:
            with open(self._path("photos.json.tmp"), "w") as f:
                json.dump({"collection": self.collection, "fit": self.fit, "fetched": self.last_ok, "photos": self.photos}, f)
            os.replace(self._path("photos.json.tmp"), self._path("photos.json"))
            with open(self._path("pinged.json"), "w") as f:
                json.dump(sorted(self.pinged), f)
        except OSError as e:
            print(f"could not save: {e}", flush=True)

    # ---- refresh ----
    def due(self):
        if not self.collection:
            return False
        wait = self.refresh if not self.error else RETRY_AFTER_ERROR
        return self.now() - self.last_try >= wait

    def refresh_now(self):
        self.last_try = self.now()
        found, page = [], 1
        pages = math.ceil(self.max_photos / PER_PAGE)
        while page <= pages:
            if not self.budget.take():
                self.error = "hourly request budget used up; trying later"
                return False
            url = f"{API}/collections/{urllib.parse.quote(self.collection)}/photos?per_page={PER_PAGE}&page={page}"
            try:
                status, body = self.client.get(url)
            except Exception as e:
                self.error = f"network: {type(e).__name__}"
                return False
            if status == 401:
                self.error = "Unsplash refused the key (401): check the Access Key in Configuration"
                return False
            if status == 404:
                self.error = "collection not found (404): check the collection link"
                return False
            if status != 200:
                self.error = f"Unsplash answered {status}"
                return False
            try:
                items = json.loads(body)
            except ValueError:
                self.error = "Unsplash sent something that is not JSON"
                return False
            if not isinstance(items, list):
                self.error = "unexpected answer from Unsplash"
                return False
            for p in items:
                e = to_entry(p, self.fit)
                if e and e["id"] and all(e["id"] != f["id"] for f in found):
                    found.append(e)
            if len(items) < PER_PAGE:
                break
            page += 1
        found = found[: self.max_photos]
        if not found:
            self.error = "the collection has no landscape photos"
            return False
        with self.lock:
            self.photos = found
            self.queue = deque(p["id"] for p in found if p.get("_ping") and p["id"] not in self.pinged)
            self.last_ok, self.error = self.now(), ""
        self._save()
        print(f"refreshed: {len(found)} photos, {len(self.queue)} new, rate limit left {self.client.remaining}", flush=True)
        return True

    def ping_one(self):
        """One download ping for one photo that joined the set. Spread out: one per PING_EVERY seconds."""
        if not self.queue or self.now() - self.last_ping < PING_EVERY:
            return False
        if not self.budget.take():
            return False
        pid = self.queue.popleft()
        photo = next((p for p in self.photos if p["id"] == pid), None)
        if not photo or not photo.get("_ping", "").startswith(API + "/"):
            return False
        self.last_ping = self.now()
        try:
            status, _ = self.client.get(photo["_ping"])
        except Exception as e:
            print(f"ping failed: {type(e).__name__}", flush=True)
            self.queue.append(pid)
            return False
        if status == 200:
            self.pinged.add(pid)
            self._save()
            return True
        if status >= 500 or status == 429:
            self.queue.append(pid)
        return False

    # ---- views ----
    def public(self):
        with self.lock:
            photos = [{k: v for k, v in p.items() if not k.startswith("_")} for p in self.photos]
        return {"settings": self.settings, "photos": photos}

    def status(self):
        return {
            "collection": self.collection or None,
            "key_set": bool(getattr(self.client, "_key", "")),
            "photos": len(self.photos),
            "last_refresh": self.last_ok or None,
            "error": self.error or None,
            "pings_waiting": len(self.queue),
            "pinged": len(self.pinged),
            "rate_limit_left": self.client.remaining,
        }


def advent_start(year):
    """(month, day) of the first Sunday of Advent: the fourth Sunday before 25 December (2026: 29 Nov)."""
    from datetime import date, timedelta
    xmas = date(year, 12, 25)
    last_sunday = xmas - timedelta(days=((xmas.weekday() + 1) % 7) or 7)   # the Sunday before Christmas Day (Advent 4)
    d = last_sunday - timedelta(days=21)
    return (d.month, d.day)


def parse_when(text):
    """'night', 'day', '06-11' (hours) and '12-01..12-26' (dates, may wrap the new year), 'christmas' (first Sunday of Advent to 31 Dec), in any mix -> (conditions, unknown words).
    Every condition must hold for the list to be active."""
    cond, bad = {}, []
    for tok in re.split(r"[\s,;]+", (text or "").strip().lower()):
        if not tok or tok in ("always", "any", "all"):
            continue
        m = re.fullmatch(r"(\d{1,2})-(\d{1,2})\.\.(\d{1,2})-(\d{1,2})", tok)
        h = re.fullmatch(r"(\d{1,2})-(\d{1,2})", tok)
        if tok in ("day", "night"):
            cond["sun"] = tok
        elif tok == "christmas":
            cond["dates"] = "christmas"       # first Sunday of Advent to 31 December, worked out for each year
        elif m and 1 <= int(m[1]) <= 12 and 1 <= int(m[3]) <= 12 and 1 <= int(m[2]) <= 31 and 1 <= int(m[4]) <= 31:
            cond["dates"] = ((int(m[1]), int(m[2])), (int(m[3]), int(m[4])))
        elif h and int(h[1]) <= 24 and int(h[2]) <= 24 and not m:
            cond["hours"] = (int(h[1]), int(h[2]))
        else:
            bad.append(tok)
    return cond, bad


class PhotoSets:
    """Several Unsplash collections, each with a 'when'. The most specific lists that are active right now are mixed.
    Specific wins: a holiday date range counts most, then day/night or hours, so holiday + night beats holiday beats night/day/hours beats always. Nothing active = every list."""

    def __init__(self, entries, night=None, now=time.time):
        # entries: [(Library, when_text)]
        self.entries, self.night, self.now = [], night, now
        self.warnings = []
        for lib, when in entries:
            cond, bad = parse_when(when)
            if bad:
                self.warnings.append(f"{lib.collection}: not understood: {' '.join(bad)}")
            self.entries.append((lib, when or "always", cond))
        self.libs = [e[0] for e in self.entries]

    def _local(self):
        from datetime import datetime
        tz = getattr(self.night, "tz", None)
        try:
            from zoneinfo import ZoneInfo
            return datetime.fromtimestamp(self.now(), ZoneInfo(tz) if tz else None)
        except Exception:
            return datetime.fromtimestamp(self.now())

    def _holds(self, cond, lv, t):
        if "sun" in cond and (lv >= 0.5) != (cond["sun"] == "night"):
            return False
        if "hours" in cond:
            a, b = cond["hours"]
            if not (a <= t.hour < b if a <= b else (t.hour >= a or t.hour < b)):
                return False
        if cond.get("dates") == "christmas":
            if not (advent_start(t.year) <= (t.month, t.day) <= (12, 31)):
                return False
        elif "dates" in cond:
            (m1, d1), (m2, d2) = cond["dates"]
            md = (t.month, t.day)
            if not ((m1, d1) <= md <= (m2, d2) if (m1, d1) <= (m2, d2) else (md >= (m1, d1) or md <= (m2, d2))):
                return False
        return True

    @staticmethod
    def _weight(cond):
        return 4 * ("dates" in cond) + 2 * ("sun" in cond) + 2 * ("hours" in cond)

    def active(self, lv=None):
        lv = (self.night.level() if self.night else 0.0) if lv is None else lv
        t = self._local()
        have = [e for e in self.entries if e[0].photos]
        ok = [e for e in have if self._holds(e[2], lv, t)]
        if not ok:
            return [e[0] for e in have]
        top = max(self._weight(e[2]) for e in ok)
        return [e[0] for e in ok if self._weight(e[2]) == top]

    def public(self, lv=None):
        use = self.active(lv)
        photos, seen = [], set()
        for lib in use:
            for p in lib.public()["photos"]:
                if p["id"] not in seen:
                    seen.add(p["id"]); photos.append(p)
        base = (use[0] if use else self.libs[0]).public()
        return {"settings": base["settings"], "photos": photos}

    def status(self):
        return [dict(lib.status(), when=when) for lib, when, _ in self.entries]


CREDITS = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Screensaver</title><style>body{{font:15px system-ui;margin:24px;max-width:760px;color:#222}}
li{{margin:4px 0}}.err{{color:#b00}}small{{color:#666}}</style></head><body>
<h2>Screensaver photos</h2><p>{status}</p>
<p><a href="saver" target="_blank">Open the screensaver page</a></p>
<h3>Credits</h3><ul>{items}</ul>
<small>Photos from <a href="https://unsplash.com/?{utm}" target="_blank" rel="noopener">Unsplash</a>, shown straight from Unsplash.</small>
<h3>Now-playing card art</h3>
<p><img src="card.webp" alt="no card art yet" style="max-width:100%;border-radius:12px"></p>
<p><input type="file" id="f" accept="image/*"> <button id="up">Upload</button> <span id="msg"></span></p>
<small>Stays on the hub only. Any image works; it is stored as WebP.</small>
<script>
document.getElementById("up").onclick = function () {{
  var f = document.getElementById("f").files[0], msg = document.getElementById("msg");
  if (!f) {{ msg.textContent = "pick an image first"; return; }}
  var img = new Image();
  img.onload = function () {{
    var c = document.createElement("canvas"); c.width = img.naturalWidth; c.height = img.naturalHeight;
    c.getContext("2d").drawImage(img, 0, 0);
    c.toBlob(function (b) {{
      fetch("card", {{ method: "POST", body: b }}).then(function (r) {{ return r.text(); }})
        .then(function (t) {{ msg.textContent = t; if (t === "saved") location.reload(); }});
    }}, "image/webp", 0.9);
  }};
  img.src = URL.createObjectURL(f);
}};
</script>
</body></html>"""


def credits_page(lib, sets=None):
    s = lib.status()
    if not s["key_set"]:
        st = '<span class="err">No Access Key yet: Settings → Apps → Screensaver photos → Configuration.</span>'
    elif not s["collection"]:
        st = '<span class="err">No collection yet: paste the collection link in Configuration.</span>'
    elif s["error"]:
        st = f'<span class="err">{escape(s["error"])}</span> ({s["photos"]} photos in use)'
    else:
        when = time.strftime("%d %b %H:%M", time.localtime(s["last_refresh"])) if s["last_refresh"] else "never"
        st = f'{s["photos"]} photos, last read {when}. Download pings waiting: {s["pings_waiting"]}.'
    items = "".join(
        f'<li><a href="{escape(p["link"])}" target="_blank" rel="noopener">Photo</a> by '
        f'<a href="{escape(p["profile"])}" target="_blank" rel="noopener">{escape(p["name"])}</a> on '
        f'<a href="https://unsplash.com/?{UTM}" target="_blank" rel="noopener">Unsplash</a></li>'
        for p in (sets.public() if sets else lib.public())["photos"])
    if sets:
        rows = "".join(f'<li>{escape(str(x["when"]))}: {x["photos"]} photos' + (f' <span class="err">{escape(x["error"])}</span>' if x["error"] else "") + "</li>" for x in sets.status())
        st += "<ul>" + rows + "</ul>" + "".join(f'<div class="err">{escape(w)}</div>' for w in sets.warnings)
    return CREDITS.format(status=st, items=items or "<li>none yet</li>", utm=UTM)


def make_handler(lib, www=WWW, nowplaying=None, data_dir=DATA, feed=None, allegra_page=None, night=None, lib_night=None, event_key="", stats=None, sets=None, menus=None, pairing=None):
    with open(os.path.join(www, "index.html"), "rb") as f:
        page = f.read()
    card_path = os.path.join(data_dir, "card.webp")
    with open(os.path.join(www, "nowplaying.js"), "rb") as f:
        npjs = f.read()
    with open(os.path.join(www, "home.html"), "rb") as f:
        homepage = f.read()
    with open(os.path.join(www, "allegra-moments.js"), "rb") as f:
        momentsjs = f.read()
    fonts = {}        # Xmind (OFL): the three weights and the licence, served from memory
    for fn in ("Xmind-Light.woff2", "Xmind-Regular.woff2", "Xmind-Medium.woff2", "OFL.txt"):
        try:
            with open(os.path.join(www, "fonts", fn), "rb") as f:
                fonts[fn] = f.read()
        except OSError:
            pass

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _paired(self):
            return bool(pairing) and pairing.paired(self.headers.get("X-Hearth-Tv-Key"))

        def _from_sidebar(self):
            return self.client_address[0] == INGRESS_PROXY and bool(self.headers.get("X-Ingress-Path"))

        def _pair(self, path):
            if not pairing:
                self._send(403, "pairing is off", "text/plain")
                return
            try:
                if path.endswith("/pair/start"):
                    if not home_network_host(self.headers.get("Host")) or self.headers.get("X-Hearth-Tv") != "1":
                        self._send(403, "only from the TV page", "text/plain")
                        return
                    self._send(200, json.dumps(pairing.start(self.client_address[0])), "application/json")
                    return
                if not self._from_sidebar():
                    self._send(403, "confirm from the Home Assistant sidebar page", "text/plain")
                    return
                n = int(self.headers.get("Content-Length") or 0)
                code = self.rfile.read(n).decode().strip() if 0 < n <= 8 else ""
                ok = pairing.confirm(code)
                self._send(200 if ok else 404, "paired" if ok else "no TV is showing that code", "text/plain")
            except (ValueError, OSError):
                self._send(400, "could not pair", "text/plain")

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path.endswith("/photos.json"):
                lv = night.level() if night else 0.0
                if sets is not None:
                    self._send(200, json.dumps(dict(sets.public(lv), night=lv)), "application/json")
                    return
                use = lib_night if (lib_night is not None and lv >= 0.5 and lib_night.photos) else lib   # night set only once it has photos
                self._send(200, json.dumps(dict(use.public(), night=lv)), "application/json")
            elif "/fonts/" in path and path.rsplit("/", 1)[-1] in fonts:
                fn = path.rsplit("/", 1)[-1]
                self._send(200, fonts[fn], "text/plain; charset=utf-8" if fn.endswith(".txt") else "font/woff2")
            elif path.endswith("/stats.json") and (not pairing or self._paired()):
                self._send(200, json.dumps(stats.view() if stats else {"rows": [], "at": 0}), "application/json")
            elif "/home/menu/" in path:
                if not menus or not home_network_host(self.headers.get("Host")):
                    self._send(403, "not available", "text/plain")
                    return
                try:
                    self._send(200, json.dumps(menus.view(path.rsplit("/", 1)[-1], self._paired())), "application/json")
                except Exception as e:
                    self._send(404 if isinstance(e, ValueError) else 502, "no answer", "text/plain")
            elif path.endswith("/allegra-moments.js"):
                self._send(200, momentsjs, "text/javascript; charset=utf-8")
            elif path.endswith("/nowplaying.js"):
                self._send(200, npjs, "text/javascript; charset=utf-8")
            elif path.endswith("/nowplaying.json"):
                d = dict(nowplaying.view() if nowplaying else {"state": "idle"}, night=night.level() if night else 0.0)
                self._send(200, json.dumps(d), "application/json")
            elif path.endswith("/allegra.json"):
                v = feed.view() if feed else {"sat": None, "mute": None, "alarm": None, "music": None}
                if pairing and not self._paired():      # her words and the timer names are for the paired TV only; the countdown stays
                    v.pop("reply", None)
                    if v.get("timers"):
                        v["timers"] = [dict(t, label="Timer" if str(t.get("label", "")).startswith("Timer") else "Alarm") for t in v["timers"]]
                self._send(200, json.dumps(v), "application/json")
            elif "/art/" in path:
                data, ctype = nowplaying.cover(path.rsplit("/", 1)[-1]) if nowplaying else (b"", "")
                if data:
                    self._send(200, data, ctype)
                else:
                    self._send(404, "no cover", "text/plain")
            elif path.endswith("/card.webp"):
                try:
                    with open(card_path, "rb") as f:
                        data = f.read()
                    self._send(200, data, image_type(data) or "application/octet-stream")
                except OSError:
                    self._send(404, "no card art yet", "text/plain")
            elif path.endswith("/status.json"):
                self._send(200, json.dumps(lib.status()), "application/json")
            elif path.endswith("/credits") or self.headers.get("X-Ingress-Path") and path.rstrip("/") in ("", "/"):
                self._send(200, credits_page(lib, sets).replace("<body>", "<body>" + (PAIR_BOX if pairing and self._from_sidebar() else ""), 1), "text/html; charset=utf-8")
            elif path.endswith("/allegra"):
                try:
                    with open(allegra_page or ALLEGRA_PAGE, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                except OSError:
                    self._send(404, "no Allegra page in the share folder yet", "text/plain")
            elif path.endswith("/home"):
                self._send(200, homepage, "text/html; charset=utf-8")
            elif path in ("/", "/index.html") or path.endswith("/saver"):
                self._send(200, page, "text/html; charset=utf-8")
            else:
                self._send(404, "not found", "text/plain")
        def _event(self):
            """POST /event {"name": "sorry", "sec": 8}: lets a Home Assistant automation trigger a moment of Allegra's.
            Needs the app option event_key in the X-Hearth-Key header (no key set = the door is shut). Names are a fixed list."""
            got = self.headers.get("X-Hearth-Key") or ""
            if not event_key or not hmac.compare_digest(got.encode(), event_key.encode()):
                self._send(403, "event key missing or wrong", "text/plain")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if 0 < n <= 500 else None
                name = body.get("name") if isinstance(body, dict) else None
            except (ValueError, TypeError):
                name = body = None
            if not feed or name not in EventBus.SPEC:
                self._send(400, "unknown event name; allowed: " + ", ".join(sorted(EventBus.SPEC)), "text/plain")
                return
            self._send(200, "ok" if feed.bus.emit(name, body.get("sec")) else "too soon (kept rare)", "text/plain")

        def _reply(self):
            """POST /reply {"text": "..."}: what Allegra just said, to show under her on the TV. Same key and door as /event."""
            got = self.headers.get("X-Hearth-Key") or ""
            if not event_key or not hmac.compare_digest(got.encode(), event_key.encode()):
                self._send(403, "event key missing or wrong", "text/plain")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if 0 < n <= 2000 else None
                text = body.get("text") if isinstance(body, dict) else None
            except (ValueError, TypeError):
                text = None
            if not feed or not isinstance(text, str) or not feed.set_reply(text):
                self._send(400, "send {\"text\": \"what she said\"}", "text/plain")
                return
            self._send(200, "ok", "text/plain")

        def _act(self):
            """POST /home/act from the TV home page on the home network. The custom header and JSON type keep other web pages out."""
            host, origin = self.headers.get("Host") or "", self.headers.get("Origin")
            if (not menus or not home_network_host(host) or self.headers.get("X-Hearth-Tv") != "1"
                    or self.headers.get("Content-Type") != "application/json" or (origin and origin != "http://" + host)):
                self._send(403, "only from the TV home page", "text/plain")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if 0 < n <= 500 else None
                if not isinstance(body, dict):
                    raise ValueError("bad body")
                menus.act(body, self._paired())
            except PermissionError:
                self._send(403, "switching is off on the TV page", "text/plain")
                return
            except (ValueError, TypeError):
                self._send(400, "not allowed", "text/plain")
                return
            except Exception as e:
                print(f"menu action failed: {type(e).__name__}", flush=True)
                self._send(502, "Home Assistant did not answer", "text/plain")
                return
            self._send(200, "ok", "text/plain")

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path.endswith("/pair/start") or path.endswith("/pair/confirm"):
                self._pair(path)
                return
            if path.endswith("/home/act"):
                self._act()
                return
            if path.endswith("/event"):
                self._event()
                return
            if path.endswith("/reply"):
                self._reply()
                return
            # Only through Home Assistant's sidebar (ingress = signed-in admin), never from the home network port.
            if not path.endswith("/card") or not self._from_sidebar():
                self._send(403, "upload only from the Home Assistant sidebar page", "text/plain")
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > CARD_MAX:
                self._send(413, "image too large (max 4 MB)", "text/plain")
                return
            data = self.rfile.read(n)
            if image_type(data) != "image/webp":
                self._send(415, "send a WebP image", "text/plain")
                return
            try:
                with open(card_path + ".tmp", "wb") as f:
                    f.write(data)
                os.replace(card_path + ".tmp", card_path)
            except OSError:
                self._send(500, "could not save", "text/plain")
                return
            self._send(200, "saved", "text/plain")
    return H


def main():
    opts = read_options()
    key = (opts.get("access_key") or "").strip()
    raw_coll = opts.get("collection") or ""
    coll = parse_collection(raw_coll)
    if raw_coll and not coll:
        print("collection setting not understood: paste the collection's link from unsplash.com", flush=True)
    lib = Library(Unsplash(key), coll if key else "", opts)
    print(f"Screensaver photos: key {'set' if key else 'NOT set'}, collection {coll or 'NOT set'}, "
          f"{len(lib.photos)} photos from last time", flush=True)

    # More lists: photo_lists = [{link, when}], plus the older collection (always) and collection_night (night).
    # Each list has its own folder under DATA/lists; all share one Unsplash rate budget.
    entries = []
    if coll:
        entries.append((lib, "always"))
    seen_ids = {coll} if coll else set()
    extra = [(parse_collection(x.get("link")), x.get("when") or "") for x in (opts.get("photo_lists") or []) if isinstance(x, dict)]
    extra.append((parse_collection(opts.get("collection_night") or ""), "night"))
    for cid, when in extra:
        if not cid or cid in seen_ids or not key:
            continue
        seen_ids.add(cid)
        d = os.path.join(DATA, "lists", cid)
        os.makedirs(d, exist_ok=True)
        entries.append((Library(lib.client, cid, opts, data_dir=d, budget=lib.budget), when))
    for raw in [x.get("link") for x in (opts.get("photo_lists") or []) if isinstance(x, dict)] + [opts.get("collection_night")]:
        if raw and not parse_collection(raw):
            print("a photo list link was not understood: paste the collection's link from unsplash.com", flush=True)
    sets = PhotoSets(entries) if entries and (len(entries) > 1 or entries[0][0] is not lib) else None
    all_libs = [e[0] for e in entries] or [lib]
    print(f"Photo lists: {len(entries)}", flush=True)

    players = opts.get("media_players") or []
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    night = NightLevel(HomeAssistant(token), opts.get("sun_entity") or "sun.sun") if token else None
    if sets:
        sets.night = night

    def night_loop():
        while True:
            try:
                night.poll()
            except Exception as e:
                print(f"night level error: {type(e).__name__}", flush=True)
            time.sleep(60)

    if night:
        threading.Thread(target=night_loop, daemon=True).start()
    np = NowPlaying(HomeAssistant(token), players) if token and players and opts.get("now_playing", True) else None
    print(f"Now playing: {len(players) if np else 0} media players", flush=True)

    def np_loop():
        while True:
            try:
                np.poll()
            except Exception as e:
                print(f"now playing error: {type(e).__name__}", flush=True)
            time.sleep(3)

    if np:
        threading.Thread(target=np_loop, daemon=True).start()

    feed = AllegraFeed(HomeAssistant(token), {k: opts.get("allegra_" + k) for k in AllegraFeed.DEFAULTS}, night=night,
                       tv=opts.get("allegra_tv"), players=opts.get("allegra_music_players"),
                       timers_url=opts.get("timers_url") if "timers_url" in opts else None) if token else None

    phrases = PhraseReader()
    spoken = SpokenReader(token, bus=feed.bus) if token and feed else None
    stats = HomeStats(HomeAssistant(token)) if token else None

    def feed_loop():
        while True:
            try:
                if feed.wanted():
                    feed.poll()
                    said = spoken.poll() if spoken else None
                    if spoken is None or not spoken.ok:
                        said = said or phrases.poll()        # fallback: Claude answers from the Phrasebook file
                    if said:
                        feed.set_reply(said)
                if stats and stats.wanted():
                    stats.poll()
            except Exception as e:
                print(f"allegra feed error: {type(e).__name__}", flush=True)
            time.sleep(1)

    if feed:
        threading.Thread(target=feed_loop, daemon=True).start()

    def loop():
        while True:
            try:
                for L in all_libs:
                    if L.due():
                        L.refresh_now()
                        if L.error:
                            print(f"refresh failed ({L.collection}): {L.error}", flush=True)
                    L.ping_one()
            except Exception as e:  # never die: log and go on
                print(f"loop error: {type(e).__name__}", flush=True)
            time.sleep(10)

    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8098), make_handler(lib, nowplaying=np, feed=feed, night=night, event_key=(opts.get("event_key") or "").strip(), stats=stats, sets=sets,
                                                           menus=HomeMenus(HomeAssistant(token)) if token else None,
                                                           pairing=TvPairing(DATA))).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
