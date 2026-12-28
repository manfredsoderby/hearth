"""Party games: rules, secrets and the web door. Run: python tests/test_party.py"""
import json
import random
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "party"))
import party          # noqa: E402
from games import Bad  # noqa: E402

fails = 0


def check(what, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", what)


def refused(fn):
    try:
        fn()
    except Bad:
        return True
    return False


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def room(count, seed=1):
    c = Clock()
    r = party.Room(now=c, rng=random.Random(seed))
    ids = {}
    for i in range(count):
        me = r.join("P%d" % i)
        ids[r.ids[me]] = me
    return r, c, ids


def do(r, me, kind, **data):
    r.act(me, dict(data, type=kind))


# room
r, c, ids = room(3)
check("first player hosts", r.host == 1)
check("name taken while owner is there", refused(lambda: r.join("p0")))
c.t += 60
new = r.join("P0")
check("a phone that lost its memory gets its seat back", r.ids[new] == 1 and len(r.players) == 3)
c.t += 20
do(r, ids[2], "host")
check("host can be taken over once the host is away", r.host == 2)
check("too few players is refused", refused(lambda: do(r, ids[2], "play", game="fishbowl")))

# fishbowl, played to the end
r, c, ids = room(5)
do(r, ids[1], "play", game="fishbowl")
for n, me in ids.items():
    do(r, me, "words", words=["a%d" % n, "b%d" % n, "c%d" % n])
g = r.game
check("bowl starts when all have written", g.phase == "ready" and len(g.cards) == 15)
check("two teams, everyone in one", sorted(g.teams[0] + g.teams[1]) == [1, 2, 3, 4, 5])
check("TV never sees a card", "card" not in r.view()["g"])
do(r, ids[g.giver], "go")
check("only the giver sees the card", [n for n, me in ids.items() if "card" in r.view(me)["g"]] == [g.giver])
card = g.card
do(r, ids[g.giver], "got", card=card)
do(r, ids[g.giver], "got", card=card)
check("a double tap scores once", sum(g.score) == 1)
c.t += 61
check("turn ends on time", r.view()["g"]["phase"] == "turn_end")
do(r, ids[1], "undo", card=card)
check("host can take a card back", sum(g.score) == 0 and len(g.bowl) == 15)
turns = 0
while g.phase != "done" and turns < 100:
    turns += 1
    if g.phase == "ready":
        do(r, ids[g.giver], "go")
    elif g.phase == "turn":
        c.t += 1
        do(r, ids[g.giver], "got", card=g.card)
    else:
        do(r, ids[1], "next")
check("three rounds finish with every card counted", g.phase == "done" and sum(g.score) == 45)

# fake artist
r, c, ids = room(4)
do(r, ids[1], "play", game="artist")
g = r.game
fake = g.fake
real = next(n for n in ids if n != fake)
check("fake does not get the word", "word" not in r.view(ids[fake])["g"] and r.view(ids[real])["g"]["word"] == g.word)
check("TV does not get the word or the fake", not {"word", "fake"} & set(r.view()["g"]))
for me in ids.values():
    do(r, me, "ready")
check("bad stroke refused", refused(lambda: do(r, ids[g._drawer()], "stroke", turn=0, points=[[1, 2], [3, 5000]])))
while g.phase == "draw":
    do(r, ids[g._drawer()], "stroke", turn=g.turn, points=[[10, 10], [500, 500]])
check("two lines each", len(g.strokes) == 8)
for n, me in ids.items():
    do(r, me, "vote", **{"for": fake if n != fake else real})
check("caught fake may guess", g.phase == "guess")
do(r, ids[fake], "guess", text="something")
do(r, ids[real], "judge", right=True) if r.host == real else do(r, ids[r.host if r.host != fake else real], "judge", right=False)
check("round scored", g.phase == "result" and sum(p["score"] for p in r.players.values()) > 0)
do(r, ids[1], "next")
do(r, ids[1], "kick", n=g.fake if g.fake != 1 else 2)
check("removing someone keeps the game going", g.phase in ("peek", "draw") and len(g.order) == 3)

# get to know you
r, c, ids = room(4)
do(r, ids[1], "play", game="know")
g = r.game
for n, me in ids.items():
    do(r, me, "answer", text="answer of %d" % n)
check("guessing starts when all answered", g.phase == "guess")
view = r.view()["g"]
check("TV does not say who wrote it", "author" not in view and view["answer"].startswith("answer of"))
while g.phase != "done":
    if g.phase == "answer":
        for me in ids.values():
            do(r, me, "answer", text="x")
    elif g.phase == "guess":
        author = g.queue[g.at]
        for me in ids.values():
            do(r, me, "guess", **{"for": author})
    else:
        do(r, ids[1], "next")
check("eight questions, a point per right guess", sum(p["score"] for p in r.players.values()) == 8 * 4 * 3)

# web door
r = party.Room()
srv = ThreadingHTTPServer(("127.0.0.1", 0), party.handler(r, {"wifi_name": "Home;net", "wifi_password": "p:w"}))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]


def call(path, body=None, ctype="application/json", headers=None):
    req = urllib.request.Request(base + path, data=body, headers=dict(headers or {}, **({"Content-Type": ctype} if body else {})))
    try:
        with urllib.request.urlopen(req, timeout=5) as x:
            return x.status, x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


for p in ("/", "/tv", "/qrcode.js", "/draw.js", "/status.json"):
    check("serves " + p, call(p)[0] == 200)
check("no path escape", call("/../party.py")[0] == 404)
code, body = call("/api/join", json.dumps({"name": "Kim"}).encode())
me = json.loads(body)["me"]
check("join works", code == 200)
check("another site's form post is refused", call("/api/join", b'{"name":"x"}', "text/plain")[0] == 400)
check("junk is refused", call("/api/act", b"[" * 5000)[0] == 400)
check("wrong shapes are refused", call("/api/act", json.dumps({"me": [1], "type": "x"}).encode())[0] == 400)
tv = json.loads(call("/api/state")[1])
phone = json.loads(call("/api/state", headers={"X-Me": me})[1])
check("Wi-Fi code on the TV only, escaped", tv["wifi"] == "WIFI:T:WPA;S:Home\\;net;P:p\\:w;;" and "wifi" not in phone)
check("secret ids never leave", me not in json.dumps(tv) + json.dumps(phone))
srv.shutdown()

print("\n%s" % ("all party tests passed" if not fails else "%d failed" % fails))
sys.exit(1 if fails else 0)
