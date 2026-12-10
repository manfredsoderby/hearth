"""Screensaver photos app: collection parsing, filtering, budget, pings, key never leaks. Run: python tests/test_screensaver.py"""
import json, os, re, sys, tempfile, threading, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, "screensaver")
import screensaver as ss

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
print("screensaver: all tests passed")
