"""News feeds app: parsing, robots, backoff, headlines, HTTP view. Run: python tests/test_newsfeeds.py"""
import json, sys, threading, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, "newsfeeds")
import newsfeeds as nf

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Old &amp; <b>bold</b></title><link>http://x/1</link><description>&lt;p&gt;Hello   world&lt;/p&gt;</description><pubDate>Mon, 07 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>New</title><link>http://x/2</link><pubDate>Tue, 08 Dec 2026 10:00:00 +0100</pubDate></item>
<item><title></title><link>http://x/3</link></item></channel></rss>"""
RDF = b"""<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
<item><title>Nature item</title><link>http://n/1</link><dc:date>2026-12-07T09:00:00Z</dc:date></item></rdf:RDF>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom item</title>
<link href="http://a/1"/><updated>2026-12-07T09:00:00Z</updated><summary>Sum</summary></entry></feed>"""
BOMB = b"""<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss><channel><item><title>&b;</title></item></channel></rss>"""

fmt, items = nf.parse_feed(RSS)
assert fmt == "rss2" and len(items) == 2, "item with empty title dropped"
assert items[0]["title"] == "Old & bold" and items[0]["summary"] == "Hello world", "tags, entities, spaces stripped"
assert items[1]["published"] > items[0]["published"], "+0100 date parsed"
assert nf.parse_feed(RDF)[0] == "rdf" and nf.parse_feed(RDF)[1][0]["published"], "RSS 1.0 (Nature) parsed"
assert nf.parse_feed(ATOM)[0] == "atom" and nf.parse_feed(ATOM)[1][0]["link"] == "http://a/1"
KRIS = b'[{"Headline":"Storm warning","Preamble":"<p>Strong wind</p>","Web":"https://k/1","ChangedDate":"2026-12-08T07:00:00+01:00","Area":[]},{"Headline":"","Web":"x"}]'
fj, ij = nf.parse_feed(KRIS)
assert fj == "json" and len(ij) == 1 and ij[0]["summary"] == "Strong wind" and ij[0]["published"] and ij[0]["link"] == "https://k/1"
assert nf.parse_feed(b'{"news": [{"title": "T", "published": "2026-12-08T07:00:00Z"}]}')[1][0]["title"] == "T"
try:
    nf.parse_feed(b"[not json"); raise SystemExit("should have refused")
except ValueError:
    pass
for bad in (BOMB, b"<html><body>captcha</body></html>", b"not xml"):
    try:
        nf.parse_feed(bad); raise SystemExit("should have refused")
    except ValueError:
        pass
assert len(nf.clean("word " * 200, 50)) <= 51
feeds, bad = nf.parse_feed_lines(["world|A|https://a/rss", "nonsense", "x|B|ftp://b"])
assert len(feeds) == 1 and len(bad) == 2

class Fake:
    def __init__(self, routes): self.routes, self.calls = routes, []
    def get(self, url, etag=None, modified=None, limit=0):
        self.calls.append(url)
        r = self.routes.get(url, (404, b"", None, None))
        if callable(r): r = r()
        return r

clock = [1_796_731_200.0]  # 8 Dec 2026 12:00 UTC
now = lambda: clock[0]
F = [{"group": "world", "name": "A", "url": "https://a.test/rss"},
     {"group": "world", "name": "Blocked", "url": "https://b.test/private/rss"},
     {"group": "science", "name": "Dead", "url": "https://c.test/rss"},
     {"group": "science", "name": "Captcha", "url": "https://d.test/rss"}]
routes = {
    "https://a.test/robots.txt": (200, b"User-agent: *\nDisallow:\n", None, None),
    "https://a.test/rss": (200, RSS, "e1", None),
    "https://b.test/robots.txt": (200, b"User-agent: *\nDisallow: /private\n", None, None),
    "https://b.test/private/rss": (200, RSS, None, None),
    "https://c.test/robots.txt": (404, b"", None, None),
    "https://d.test/robots.txt": (404, b"", None, None),
    "https://d.test/rss": (200, b"<html>Are you a robot?</html>", None, None),
}
fk = Fake(routes)
p = nf.Poller(F, fk, 600, 30, now=now)
assert p.run_due() == 4
h = {r["name"]: r for r in p.health()["rows"]}
assert h["A"]["status"] == "ok" and h["A"]["items"] == 2 and h["A"]["format"] == "rss2" and h["A"]["robots"] == "allowed"
assert 0 < h["A"]["newest_age_s"] < 10**6
assert h["Blocked"]["robots"] == "DISALLOWED" and "https://b.test/private/rss" not in fk.calls, "robots disallow = never fetched"
assert h["Dead"]["status"] == "HTTP 404" and h["Captcha"]["status"].startswith("error"), "captcha page = failure, not data"
assert p.health()["ok"] == 1
hl = p.headlines()
assert [i["title"] for i in hl] == ["New", "Old & bold"] and hl[0]["source"] == "A"
assert p.headlines(group="science") == [], "failed feeds give no items"
POL = b'[{"id":1,"datetime":"2026-12-08 18:35:41 +01:00","name":"08 december 18.35, Trafikolycka, Stockholm","summary":"Bil mot cykel.","url":"/aktuellt/handelser/1/","type":"Trafikolycka"}]'
pj = nf.parse_feed(POL)[1][0]
assert pj["title"].startswith("08 december") and pj["published"] == nf.parse_date("2026-12-08T17:35:41Z") and pj["summary"] == "Bil mot cykel."
# empty JSON alert list = ok, not a failure
pe = nf.Poller([{"group": "sweden", "name": "Alerts", "url": "https://k.test/v3/news"}],
               Fake({"https://k.test/robots.txt": (404, b"", None, None), "https://k.test/v3/news": (200, b"[]", None, None)}), 600, 30, now=now)
pe.run_due(); r = pe.health()["rows"][0]
assert r["status"] == "ok (no items now)" and r["fails_in_a_row"] == 0 and pe.health()["ok"] == 1
# not due again until the interval passes
assert p.run_due() == 0
clock[0] += 601
assert p.run_due() == 4
# backoff: Dead keeps failing -> slowed after 3 in a row
for _ in range(3):
    clock[0] += 10**5; p.run_due()
d = {r["name"]: r for r in p.health()["rows"]}["Dead"]
assert d["fails_in_a_row"] >= 3 and d["slowed_to_s"] > 600, d
# recovery resets
fk.routes["https://c.test/rss"] = (200, ATOM, None, None)
clock[0] += 10**5; p.run_due()
d = {r["name"]: r for r in p.health()["rows"]}["Dead"]
assert d["status"] == "ok" and d["fails_in_a_row"] == 0 and "slowed_to_s" not in d
# 304 keeps items
fk.routes["https://a.test/rss"] = (304, b"", "e1", None)
clock[0] += 10**5; p.run_due()
a = {r["name"]: r for r in p.health()["rows"]}["A"]
assert a["status"] == "ok (not modified)" and len(p.headlines(group="world")) == 2
# robots 403 = disallow, unreadable robots = allow with a note
rb = nf.Robots(Fake({"https://e.test/robots.txt": (403, b"", None, None)}), now)
assert rb.check("https://e.test/x")[0] is False
class Boom:
    def get(self, *a, **k): raise OSError("net down")
ok, note = nf.Robots(Boom(), now).check("https://f.test/x")
assert ok and "unreadable" in note
# HTTP view
srv = ThreadingHTTPServer(("127.0.0.1", 0), nf.make_handler(p))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
hj = json.load(urllib.request.urlopen(base + "/health.json"))
assert hj["feeds"] == 4 and len(hj["rows"]) == 4
assert json.load(urllib.request.urlopen(base + "/headlines.json?group=world&n=1"))[0]["title"] == "New"
assert b"News feeds" in urllib.request.urlopen(base + "/").read()
srv.shutdown()
# spoken lines (sensor.allegra_news)
clock[0] = 1_796_731_200.0  # earlier tests moved the clock days ahead; 8 Dec 12:00 UTC again
def rss(title, stamp): return ("<?xml version='1.0'?><rss version='2.0'><channel><item><title>%s</title><link>http://x</link><pubDate>%s</pubDate></item></channel></rss>" % (title, stamp)).encode()
SF = [{"group": "sweden", "name": "SVT Nyheter", "url": "https://svt.test/rss"},
      {"group": "sweden", "name": "Dagens Nyheter", "url": "https://dn.test/rss"},
      {"group": "sweden", "name": "Svenska Dagbladet", "url": "https://svd.test/rss"},
      {"group": "sweden-press", "name": "Aftonbladet", "url": "https://ab.test/rss"},
      {"group": "alerts", "name": "Krisinformation", "url": "https://kris.test/v3"},
      {"group": "police", "name": "Polisen", "url": "https://pol.test/api"}]
LONG = "En mycket lång rubrik " * 12
POL = json.dumps([{"name": "8 december 15.51, Brand, Stockholm", "summary": "s", "url": "/a", "datetime": "2026-12-08 15:51:12 +01:00"},
                  {"name": "8 december 14.00, Stöld, Stockholm", "summary": "s", "url": "/b", "datetime": "2026-12-08 14:00:00 +01:00"}]).encode()
sroutes = {"https://svt.test/rss": (200, rss("SVT rubrik", "Tue, 08 Dec 2026 10:00:00 +0100"), None, None),
           "https://dn.test/rss": (200, rss("Gammal DN rubrik", "Thu, 03 Dec 2026 10:00:00 +0100"), None, None),
           "https://svd.test/rss": (200, rss(LONG, "Tue, 08 Dec 2026 11:00:00 +0100"), None, None),
           "https://ab.test/rss": (200, rss("Kvällstidning rubrik", "Tue, 08 Dec 2026 11:00:00 +0100"), None, None),
           "https://kris.test/v3": (200, b"[]", None, None),
           "https://pol.test/api": (200, POL, None, None)}
for h in ("svt", "dn", "svd", "ab", "kris", "pol"):
    sroutes[f"https://{h}.test/robots.txt"] = (404, b"", None, None)
sp = nf.Poller(SF, Fake(sroutes), 600, 30, now=now)
sp.run_due()
L = nf.compose(sp)
assert L["sweden"].startswith("From the web. SVT Nyheter: SVT rubrik. "), L["sweden"]
assert "Gammal DN rubrik" not in L["sweden"] and "Dagens Nyheter" not in L["sweden"], "5-day-old headline not read out"
assert "Kvällstidning" not in L["sweden"], "group sweden-press is never read out"
assert "Svenska Dagbladet: En mycket lång" in L["sweden"] and len(L["sweden"]) < 200, "long title cut at a word"
assert L["alerts"] == "From Krisinformation: there are no crisis notices right now."
assert L["police"].startswith("From Polismyndigheten, Stockholm: 8 december 15.51, Brand, Stockholm."), L["police"]
assert nf.short("a b c", 3) == "a b" and nf.short("abcdef", 3) == "abc"
# nothing fresh, source down
sroutes["https://svt.test/rss"] = (500, b"", None, None)
sp2 = nf.Poller([SF[0], SF[4]], Fake({**sroutes, "https://kris.test/v3": (500, b"", None, None)}), 600, 30, now=now)
sp2.run_due()
L2 = nf.compose(sp2)
assert L2["sweden"] == "I have no fresh Swedish headlines right now." and L2["alerts"] == "I cannot reach Krisinformation right now."
assert L2["police"] == "I have no police report source set up."
# publisher: right URL, token, body
got = {}
class Hub(nf.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        got["path"], got["auth"] = self.path, self.headers.get("Authorization")
        got["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
hs = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
threading.Thread(target=hs.serve_forever, daemon=True).start()
pub = nf.HubPublisher("tok", f"http://127.0.0.1:{hs.server_address[1]}/core/api")
assert pub.publish(L, 6, now()) is True
assert got["path"] == "/core/api/states/sensor.allegra_news" and got["auth"] == "Bearer tok"
assert got["body"]["state"] == "ok" and got["body"]["attributes"]["sweden"] == L["sweden"] and got["body"]["attributes"]["feeds_ok"] == 6
hs.shutdown()
assert nf.HubPublisher("t", "http://127.0.0.1:1/x").publish(L, 1, now()) is False, "hub down = False, no crash"
print("newsfeeds tests passed")
