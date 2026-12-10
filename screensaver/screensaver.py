"""Screensaver photos: one Unsplash collection, read once a day, served to the Hearth TV app.

Standard library only. HTTP on port 8098 (home network + Home Assistant ingress):
  /             the screensaver page (the TV app opens it after 5 min without a key press)
  /photos.json  public photo list + display settings (no key, no download links)
  /credits      status and photo credits with working links (the sidebar page)
  /status.json  status only

Unsplash API rules followed (help.unsplash.com, API guidelines, read 10 Dec 2026):
  - The Access Key stays on the hub (app option, password field). It is never sent to a page or logged.
  - Images are hotlinked from the urls the API returns; the ixid tag is kept.
  - Each photo gets ONE download ping when it joins the set (like "set as background"), never again.
  - Credit on screen: "Photo by <name> on Unsplash", links carry utm_source=hearth&utm_medium=referral.
  - Demo limit is 50 API requests per hour: this app never makes more than REQUEST_BUDGET per hour.
"""
import json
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
    def __init__(self, client, collection, opts, data_dir=DATA, now=time.time):
        self.client, self.collection, self.now, self.data_dir = client, collection, now, data_dir
        self.fit = opts.get("fit", "fill")
        self.max_photos = int(opts.get("max_photos", 60))
        self.refresh = int(opts.get("refresh_hours", 24)) * 3600
        self.settings = {
            "seconds": int(opts.get("seconds_per_photo", 60)),
            "fade": int(opts.get("fade_seconds", 3)),
            "fit": self.fit,
        }
        self.budget = RateBudget(now=now)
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


CREDITS = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Screensaver</title><style>body{{font:15px system-ui;margin:24px;max-width:760px;color:#222}}
li{{margin:4px 0}}.err{{color:#b00}}small{{color:#666}}</style></head><body>
<h2>Screensaver photos</h2><p>{status}</p>
<p><a href="saver" target="_blank">Open the screensaver page</a></p>
<h3>Credits</h3><ul>{items}</ul>
<small>Photos from <a href="https://unsplash.com/?{utm}" target="_blank" rel="noopener">Unsplash</a>, shown straight from Unsplash.</small>
</body></html>"""


def credits_page(lib):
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
        for p in lib.public()["photos"])
    return CREDITS.format(status=st, items=items or "<li>none yet</li>", utm=UTM)


def make_handler(lib, www=WWW):
    with open(os.path.join(www, "index.html"), "rb") as f:
        page = f.read()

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

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path.endswith("/photos.json"):
                self._send(200, json.dumps(lib.public()), "application/json")
            elif path.endswith("/status.json"):
                self._send(200, json.dumps(lib.status()), "application/json")
            elif path.endswith("/credits") or self.headers.get("X-Ingress-Path") and path.rstrip("/") in ("", "/"):
                self._send(200, credits_page(lib), "text/html; charset=utf-8")
            elif path in ("/", "/index.html") or path.endswith("/saver"):
                self._send(200, page, "text/html; charset=utf-8")
            else:
                self._send(404, "not found", "text/plain")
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

    def loop():
        while True:
            try:
                if lib.due():
                    lib.refresh_now()
                    if lib.error:
                        print(f"refresh failed: {lib.error}", flush=True)
                lib.ping_one()
            except Exception as e:  # never die: log and go on
                print(f"loop error: {type(e).__name__}", flush=True)
            time.sleep(10)

    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8098), make_handler(lib)).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
