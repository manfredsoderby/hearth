"""News feeds: polls a short list of public feeds into memory and checks each one.

Standard library only. Read-only HTTP view on port 8099 (Home Assistant ingress, and other apps on the hub):
  /health.json     one line per feed: status, items, newest item age, speed, robots result, errors
  /headlines.json  newest items (?group=world&n=10)
  /               a small page that shows health.json
Nothing is stored on disk except the last health report in /data. Items live in memory only.
"""
import html
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from collections import deque
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MAX_BYTES = 2_000_000
ROBOTS_TTL = 24 * 3600
BACKOFF_AFTER = 3          # consecutive failures before the feed is slowed down
BACKOFF_FACTOR = 4
BACKOFF_MAX = 6 * 3600


def read_options(path="/data/options.json"):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def parse_feed_lines(lines):
    """'group|name|url' -> dicts. Lines that do not fit are returned in 'bad'."""
    feeds, bad = [], []
    for line in lines or []:
        parts = [p.strip() for p in str(line).split("|", 2)]
        if len(parts) == 3 and parts[2].startswith(("http://", "https://")):
            feeds.append({"group": parts[0] or "other", "name": parts[1] or parts[2], "url": parts[2]})
        else:
            bad.append(str(line))
    return feeds, bad


# ---------- parsing ----------

def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


def clean(text, limit=300):
    """Strip tags, entities and extra spaces; cut at a whole word."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def parse_date(value):
    """RFC 822 or ISO 8601 -> epoch seconds (UTC), or None."""
    value = (value or "").strip()
    if not value:
        return None
    value = re.sub(r"\s+([+-]\d\d:?\d\d)$", r"\1", value)  # "2026-12-08 18:35:41 +01:00" (Polisen)
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


JSON_KEYS = {
    "title": ("Headline", "headline", "title", "Title", "name"),
    "summary": ("Preamble", "preamble", "description", "summary", "Description"),
    "link": ("Web", "web", "url", "link", "Url"),
    "date": ("ChangedDate", "Published", "Updated", "published", "updated", "pubDate", "date", "created", "datetime"),
}


def _first(d, names):
    for n in names:
        v = d.get(n)
        if isinstance(v, (str, int, float)) and str(v).strip():
            return str(v)
    return ""


def parse_json_feed(data):
    """A JSON list (or an object holding one) of news items -> items. Field names as in Krisinformation's API v3 and common variants."""
    try:
        doc = json.loads(data)
    except ValueError as e:
        raise ValueError(f"not JSON: {e}")
    rows = doc if isinstance(doc, list) else next((v for v in doc.values() if isinstance(v, list)), []) if isinstance(doc, dict) else []
    items = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = clean(_first(r, JSON_KEYS["title"]), 200)
        if not title:
            continue
        items.append({"title": title, "summary": clean(_first(r, JSON_KEYS["summary"]), 300),
                      "link": _first(r, JSON_KEYS["link"]), "published": parse_date(_first(r, JSON_KEYS["date"]))})
    return items


def parse_feed(data):
    """RSS 2.0, RSS 1.0 (RDF), Atom or a JSON news list (bytes) -> (format, items). Raises ValueError for anything else."""
    if data.lstrip()[:1] in (b"{", b"["):
        return "json", parse_json_feed(data)
    head = data[:4096].lower()
    if b"<!entity" in data[:20000].lower() or b"<!doctype" in head and b"[" in head:
        raise ValueError("DTD or entity declarations are not accepted")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ValueError(f"not XML: {e}")
    kind = _local(root.tag).lower()
    if kind == "rss":
        fmt, nodes = "rss2", [e for e in root.iter() if _local(e.tag) == "item"]
    elif kind == "rdf":
        fmt, nodes = "rdf", [e for e in root.iter() if _local(e.tag) == "item"]
    elif kind == "feed":
        fmt, nodes = "atom", [e for e in root.iter() if _local(e.tag) == "entry"]
    else:
        raise ValueError(f"unknown root element {kind}")
    items = []
    for n in nodes:
        f = {}
        for child in n:
            name = _local(child.tag).lower()
            if name in ("title", "description", "summary", "pubdate", "date", "published", "updated", "guid", "id") and name not in f:
                f[name] = _text(child)
            elif name == "link" and "link" not in f:
                f["link"] = (child.get("href") or _text(child)).strip()
        when = parse_date(f.get("pubdate") or f.get("date") or f.get("published") or f.get("updated"))
        title = clean(f.get("title"), 200)
        if not title:
            continue
        items.append({
            "title": title,
            "summary": clean(f.get("description") or f.get("summary"), 300),
            "link": f.get("link", ""),
            "published": when,
        })
    return fmt, items


# ---------- fetching ----------

class Fetcher:
    """Real network access. Tests replace it."""

    def __init__(self, user_agent, timeout):
        self.ua = user_agent
        self.timeout = timeout

    def get(self, url, etag=None, modified=None, limit=MAX_BYTES):
        req = urllib.request.Request(url, headers={
            "User-Agent": self.ua,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.5",
            "Accept-Encoding": "identity",
        })
        if etag:
            req.add_header("If-None-Match", etag)
        if modified:
            req.add_header("If-Modified-Since", modified)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read(limit + 1)
                if len(body) > limit:
                    raise ValueError("feed larger than limit")
                return r.status, body, r.headers.get("ETag"), r.headers.get("Last-Modified")
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return 304, b"", etag, modified
            return e.code, b"", None, None


class Robots:
    """robots.txt per host, cached 24 h. Unknown or unreachable robots = allowed (that is the standard), but it is reported."""

    def __init__(self, fetcher, now=time.time):
        self.f = fetcher
        self.now = now
        self.cache = {}

    def check(self, url):
        p = urlparse(url)
        host = f"{p.scheme}://{p.netloc}"
        hit = self.cache.get(host)
        if not hit or self.now() - hit[0] > ROBOTS_TTL:
            rp = urllib.robotparser.RobotFileParser()
            state = "ok"
            try:
                status, body, _, _ = self.f.get(host + "/robots.txt", limit=500_000)
                if status == 200:
                    rp.parse(body.decode("utf-8", "replace").splitlines())
                elif status in (401, 403):
                    rp.parse(["User-agent: *", "Disallow: /"])
                    state = f"robots {status}: treated as disallow"
                else:
                    rp.parse([])
                    state = f"robots {status}: treated as allow"
            except Exception as e:  # network trouble: allow, say so
                rp.parse([])
                state = f"robots unreadable ({type(e).__name__}): treated as allow"
            hit = (self.now(), rp, state)
            self.cache[host] = hit
        _, rp, state = hit
        path = (p.path or "/") + (("?" + p.query) if p.query else "")
        return rp.can_fetch("*", host + path), state


# ---------- the poller ----------

class Poller:
    def __init__(self, feeds, fetcher, interval, keep_items, now=time.time, robots=None):
        self.feeds = feeds
        self.f = fetcher
        self.interval = interval
        self.keep = keep_items
        self.now = now
        self.robots = robots or Robots(fetcher, now)
        self.lock = threading.Lock()
        self.state = {x["url"]: {"fails": 0, "next": 0.0, "etag": None, "modified": None, "items": deque(maxlen=keep_items),
                                 "health": {"name": x["name"], "group": x["group"], "url": x["url"], "status": "not checked yet"}}
                      for x in feeds}

    def check_one(self, feed):
        st = self.state[feed["url"]]
        h = {"name": feed["name"], "group": feed["group"], "url": feed["url"], "checked": int(self.now())}
        t0 = time.monotonic()
        try:
            allowed, rnote = self.robots.check(feed["url"])
            h["robots"] = "allowed" if allowed else "DISALLOWED"
            if rnote != "ok":
                h["robots_note"] = rnote
            if not allowed:
                st["fails"] += 1
                h["status"] = "blocked by robots.txt: not fetched"
                return self._finish(st, h, t0, ok=False)
            code, body, etag, modified = self.f.get(feed["url"], st["etag"], st["modified"])
            h["http"] = code
            if code == 304:
                h["status"] = "ok (not modified)"
                st["fails"] = 0
                return self._finish(st, h, t0, ok=True)
            if code != 200:
                st["fails"] += 1
                h["status"] = f"HTTP {code}"
                return self._finish(st, h, t0, ok=False)
            fmt, items = parse_feed(body)
            if not items and fmt == "json":
                # An empty list is a real answer for an alert feed (no notices right now), not a failure.
                st["fails"] = 0
                with self.lock:
                    st["items"].clear()
                h.update({"status": "ok (no items now)", "format": fmt, "items": 0, "bytes": len(body), "newest_age_s": None})
                return self._finish(st, h, t0, ok=True)
            if not items:
                st["fails"] += 1
                h["status"] = "parsed but no items"
                h["format"] = fmt
                return self._finish(st, h, t0, ok=False)
            st["etag"], st["modified"] = etag, modified
            st["fails"] = 0
            items.sort(key=lambda i: i["published"] or 0, reverse=True)
            with self.lock:
                st["items"].clear()
                st["items"].extend(items[: self.keep])
            dated = [i["published"] for i in items if i["published"]]
            h.update({"status": "ok", "format": fmt, "items": len(items), "bytes": len(body),
                      "newest_age_s": int(self.now() - max(dated)) if dated else None,
                      "dated_items": len(dated)})
            return self._finish(st, h, t0, ok=True)
        except Exception as e:
            st["fails"] += 1
            h["status"] = f"error: {type(e).__name__}: {str(e)[:120]}"
            return self._finish(st, h, t0, ok=False)

    def _finish(self, st, h, t0, ok):
        h["ms"] = int((time.monotonic() - t0) * 1000)
        h["fails_in_a_row"] = st["fails"]
        wait = self.interval
        if st["fails"] >= BACKOFF_AFTER:
            wait = min(self.interval * BACKOFF_FACTOR ** (st["fails"] - BACKOFF_AFTER + 1), BACKOFF_MAX)
            h["slowed_to_s"] = int(wait)
        st["next"] = self.now() + wait
        with self.lock:
            st["health"] = h
        return h

    def run_due(self):
        """Check every feed whose time has come; one at a time, so the hub sees one request at once."""
        n = 0
        for feed in self.feeds:
            if self.now() >= self.state[feed["url"]]["next"]:
                self.check_one(feed)
                n += 1
        return n

    def health(self):
        with self.lock:
            rows = [dict(self.state[x["url"]]["health"]) for x in self.feeds]
        ok = sum(1 for r in rows if r.get("status", "").startswith("ok"))
        return {"time": int(self.now()), "feeds": len(rows), "ok": ok, "interval_s": self.interval, "rows": rows}

    def headlines(self, group=None, n=10):
        with self.lock:
            items = []
            for x in self.feeds:
                if group and x["group"] != group:
                    continue
                for i in self.state[x["url"]]["items"]:
                    items.append({**i, "source": x["name"], "group": x["group"]})
        items.sort(key=lambda i: i["published"] or 0, reverse=True)
        return items[:n]


# ---------- spoken lines for Allegra (pushed to one Home Assistant sensor) ----------

SPOKEN_MAX_AGE = 36 * 3600     # a headline older than this is not read out
SENSOR = "sensor.allegra_news"


def short(text, limit=110):
    """Cut at a whole word."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != " ":          # the limit falls inside a word: drop that word
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",;:- ") or text[:limit]


def compose(poller):
    """Ready-made sentences. Group 'sweden' = trusted sources (read out with their names), 'alerts' = Krisinformation,
    'police' = Polisen. Groups such as 'sweden-press' and 'world' are never read out here."""
    now = poller.now()
    out = {}
    with poller.lock:
        def feeds_in(group):
            return [x for x in poller.feeds if x["group"] == group]

        def newest(feed, n=1, fresh=True):
            st = poller.state[feed["url"]]
            items = sorted(st["items"], key=lambda i: i["published"] or 0, reverse=True)
            if fresh:
                items = [i for i in items if i["published"] is None or now - i["published"] <= SPOKEN_MAX_AGE]
            return items[:n]

        parts = []
        for f in feeds_in("sweden"):
            for i in newest(f, 1):
                parts.append(f"{f['name']}: {short(i['title'])}")
        out["sweden"] = ("From the web. " + ". ".join(parts) + ".") if parts else "I have no fresh Swedish headlines right now."

        alerts = feeds_in("alerts")
        if not alerts:
            out["alerts"] = "I have no crisis notice source set up."
        else:
            f = alerts[0]
            st = poller.state[f["url"]]
            ok = st["health"].get("status", "").startswith("ok")
            items = newest(f, 2, fresh=False)
            if not ok:
                out["alerts"] = "I cannot reach Krisinformation right now."
            elif not items:
                out["alerts"] = "From Krisinformation: there are no crisis notices right now."
            else:
                out["alerts"] = "From Krisinformation: " + ". ".join(short(i["title"], 120) for i in items) + "."

        police = feeds_in("police")
        if not police:
            out["police"] = "I have no police report source set up."
        else:
            items = newest(police[0], 3)
            out["police"] = ("From Polismyndigheten, Stockholm: " + ". ".join(short(i["title"], 90) for i in items) + ".") if items \
                else "I have no fresh police reports right now."
    return out


class HubPublisher:
    """Sets sensor.allegra_news through Home Assistant's REST API (via the Supervisor proxy); the feed lines are the attributes."""

    def __init__(self, token, base="http://supervisor/core/api", timeout=5):
        self.token, self.base, self.timeout = token, base.rstrip("/"), timeout
        self.last = None

    def publish(self, lines, feeds_ok, now):
        body = {"state": "ok", "attributes": {"friendly_name": "Allegra news", "icon": "mdi:newspaper-variant-outline",
                                             "feeds_ok": feeds_ok, "updated": datetime.fromtimestamp(now, timezone.utc).isoformat(), **lines}}
        data = json.dumps(body).encode()
        req = urllib.request.Request(f"{self.base}/states/{SENSOR}", data=data, method="POST",
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status in (200, 201)
        except (urllib.error.URLError, OSError) as e:
            print(f"could not set {SENSOR}: {e}", flush=True)
            return False


# ---------- the HTTP view ----------

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>News feeds</title><style>body{font:14px system-ui;margin:1rem;max-width:60rem}td,th{padding:.25rem .6rem;text-align:left;border-bottom:1px solid #ddd}
.ok{color:#287a3e}.bad{color:#b3261e}</style><h1>News feeds</h1><p id=sum></p><table id=t></table>
<script>
fetch('health.json').then(r=>r.json()).then(h=>{
 document.getElementById('sum').textContent=h.ok+' of '+h.feeds+' feeds ok, checked every '+h.interval_s+' s';
 let rows='<tr><th>Feed<th>Group<th>Status<th>Items<th>Newest<th>ms<th>Robots</tr>';
 for(const r of h.rows){const age=r.newest_age_s==null?'':(r.newest_age_s<5400?Math.round(r.newest_age_s/60)+' min':Math.round(r.newest_age_s/3600)+' h');
  rows+='<tr><td>'+r.name+'<td>'+r.group+'<td class='+((r.status||'').startsWith('ok')?'ok':'bad')+'>'+(r.status||'')+'<td>'+(r.items||'')+'<td>'+age+'<td>'+(r.ms||'')+'<td>'+(r.robots||'')+'</tr>'}
 document.getElementById('t').innerHTML=rows});
</script>"""


def make_handler(poller):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            path = u.path.rstrip("/") or "/"
            if path.endswith("health.json"):
                self._send(200, json.dumps(poller.health()), "application/json")
            elif path.endswith("headlines.json"):
                try:
                    n = max(1, min(100, int(q.get("n", ["10"])[0])))
                except ValueError:
                    n = 10
                self._send(200, json.dumps(poller.headlines(q.get("group", [None])[0], n)), "application/json")
            elif path == "/" or path.endswith("index.html") or path == "":
                self._send(200, PAGE, "text/html; charset=utf-8")
            else:
                self._send(404, "not found", "text/plain")
    return H


def main():
    opts = read_options()
    contact = opts.get("contact_url") or "https://github.com/manfredsoderby/hearth"
    ua = f"HearthNewsFeeds/0.1 (+{contact})"
    feeds, bad = parse_feed_lines(opts.get("feeds"))
    for b in bad:
        print(f"ignored feed line (need group|name|https://url): {b}", flush=True)
    fetcher = Fetcher(ua, float(opts.get("timeout_seconds", 5)))
    poller = Poller(feeds, fetcher, int(opts.get("interval_seconds", 600)), int(opts.get("keep_items", 30)))
    print(f"News feeds: {len(feeds)} feeds, every {poller.interval} s, User-Agent {ua}", flush=True)

    token = os.environ.get("SUPERVISOR_TOKEN", "")
    pub = HubPublisher(token) if token and opts.get("publish", True) else None
    every = int(opts.get("publish_every_seconds", 60))
    last_pub = [0.0]
    if pub is None:
        print("Not publishing to Home Assistant (no token or publish off)", flush=True)

    def loop():
        while True:
            try:
                poller.run_due()
                h = poller.health()
                if pub and time.time() - last_pub[0] >= every:
                    last_pub[0] = time.time()
                    pub.publish(compose(poller), h["ok"], time.time())
                try:
                    with open("/data/health.json", "w") as f:
                        json.dump(h, f)
                except OSError:
                    pass
            except Exception as e:  # never die: log and go on
                print(f"poll loop error: {type(e).__name__}: {e}", flush=True)
            time.sleep(5)

    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8099), make_handler(poller)).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
