"""Party games: rules, secrets and the web door. Run: python tests/test_party.py"""
import json
import random
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "party"))
import colour         # noqa: E402
import duo            # noqa: E402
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

# ---- two-player games -------------------------------------------------------------------------
r, c, ids = room(2)
do(r, ids[1], "play", game="quiz")
g = r.game
check("quiz starts with two", g.phase == "starter")
view = r.view()["g"]
check("no screen sees the answer early", "answer" not in view and "answer" not in r.view(ids[1])["g"])
do(r, ids[1], "answer", card=g.card(), text="certainly wrong")
do(r, ids[1], "answer", card=g.card(), text=g.q["answers"][0])
check("one try each on a starter", g.phase == "starter" and r.players[1]["score"] == 0)
right = g.q["answers"][0]
do(r, ids[2], "answer", card=g.card(), text=right)
check("first right answer takes the starter", g.phase == "starter_done" and g.owner == 2 and r.players[2]["score"] == 10)
old = g.card()
do(r, ids[1], "next", card=old)
do(r, ids[1], "next", card=old)
check("a second tap on Next does not skip", g.phase == "bonus" and g.at == 0)
do(r, ids[1], "answer", card=g.card(), text=g.q["answers"][0])
check("only the owner answers a bonus", g.phase == "bonus")
do(r, ids[2], "answer", card=g.card(), text="certainly wrong")
do(r, ids[2], "count", card=g.card(), **{"for": 2})
check("nobody counts their own miss", r.players[2]["score"] == 10)
do(r, ids[1], "count", card=g.card(), **{"for": 2})
check("the other player can count it", r.players[2]["score"] == 15)
bad = g.q["q"]
do(r, ids[1], "flag", card=g.card())
check("a flagged question is remembered", bad in r.memory.get("flagged"))
for _ in range(80):
    if g.phase == "done":
        break
    if g.phase in ("starter", "bonus"):
        for me in list(ids.values()):
            do(r, me, "pass", card=g.card())
    else:
        do(r, ids[1], "next", card=g.card())
check("quiz reaches the end", g.phase == "done" and r.view()["g"]["phase"] == "done")
first = {q["q"] for q in g.starters}
do(r, ids[1], "play", game="quiz")
check("the next quiz asks new starters", not first & {q["q"] for q in r.game.starters})

r, c, ids = room(2)
do(r, ids[1], "play", game="connections")
g = r.game
walls = r.view()["g"]["walls"]
check("a wall each, different puzzles", len(walls) == 2 and g.walls[1]["puzzle"] is not g.walls[2]["puzzle"])
check("links and groups stay secret", not walls[0]["groups"] and len(walls[0]["words"]) == 16)
a, b = g.walls[1]["puzzle"]["groups"][0]["items"], g.walls[1]["puzzle"]["groups"][1]["items"]
do(r, ids[1], "group", card=1, words=a[:3] + b[:1])
check("one away is told, no limit", g.walls[1]["note"] == "One away!" and g.phase == "play")
do(r, ids[1], "group", card=1, words=a)
check("a group scores", r.players[1]["score"] == 1 and len(g.walls[1]["words"]) == 12)
check("the other wall is untouched", len(g.walls[2]["words"]) == 16)
c.t += 121
view = r.view()["g"]
check("two minutes, then name the links", view["phase"] == "name" and len(view["walls"][1]["groups"]) == 4 and "link" not in view["walls"][1]["groups"][0])
do(r, ids[1], "group", card=1, words=b)
check("no groups after time", len(g.walls[1]["solved"]) == 1)
first = view["walls"][0]["groups"][0]["id"]
right = g.walls[1]["puzzle"]["groups"][first]["link"]
do(r, ids[1], "name", card=1, links=[right, "something", "", ""])
do(r, ids[2], "name", card=1, links=["", "", "", "loose words"])
check("an exact link is accepted at once", g.phase == "judge" and r.players[1]["score"] == 2)
open_one = next(i for i in range(4) if i not in g.walls[1]["judged"])
do(r, ids[1], "judge", card=1, group=open_one, right=True, **{"for": 1})
check("nobody judges their own", open_one not in g.walls[1]["judged"])
do(r, ids[2], "judge", card=1, group=open_one, right=True, **{"for": 1})
check("the other player accepts", r.players[1]["score"] == 3)
do(r, ids[1], "move_on", card=1)
check("the host can stop waiting", g.phase == "done")
do(r, ids[2], "next", card=1)
check("two new walls", g.phase == "play" and g.round == 2)
for n in (1, 2):
    for grp in list(g.walls[n]["puzzle"]["groups"])[:3]:
        do(r, ids[n], "group", card=2, words=grp["items"])
check("both walls solved ends the clock early", g.phase == "name" and len(g.walls[1]["solved"]) == 4)
before = r.players[1]["score"]
for n in (1, 2):
    order = g._order(g.walls[n])
    do(r, ids[n], "name", card=2, links=[g.walls[n]["puzzle"]["groups"][i]["link"] for i in order])
check("a perfect wall earns the bonus", g.phase == "done" and r.players[1]["score"] == before + 4 + 2)

r, c, ids = room(2)
do(r, ids[1], "play", game="colour")
g = r.game
check("secret colour hidden", "secret" not in r.view()["g"] and "secret" not in r.view(ids[1])["g"])
check("unknown colour is explained", refused(lambda: do(r, ids[1], "guess", card=1, text="qqqzzz")))
do(r, ids[1], "guess", card=1, text="Black")
do(r, ids[1], "stop", card=1)
do(r, ids[2], "guess", card=1, text="White")
do(r, ids[2], "stop", card=1)
check("closest takes the round", g.phase == "result" and g.winners and "secret" in r.view()["g"])
do(r, ids[1], "next", card=1)
name = g.secret[0]
do(r, ids[2], "guess", card=2, text=name)
check("exact colour wins at once", g.phase == "result" and g.winners == [2] and g.guesses[0]["score"] == 100)
do(r, ids[1], "next", card=2)
do(r, ids[1], "stop", card=3)
do(r, ids[2], "stop", card=3)
do(r, ids[1], "next", card=3)
check("three colours end the game", g.phase == "done")

r, c, ids = room(2)
do(r, ids[1], "play", game="us")
g = r.game
about, other = g.about, 3 - g.about
check("four choices", len(g.options) == 4)
do(r, ids[about], "answer", card=0, pick=2)
check("picks hidden until all are in", "picks" not in r.view()["g"] and r.view(ids[other])["g"]["mine"] is None)
do(r, ids[other], "answer", card=0, pick=7)
check("junk pick ignored", g.phase == "answer")
do(r, ids[other], "answer", card=0, pick=2)
check("same pick scores by itself", g.phase == "reveal" and r.players[other]["score"] == 1 and r.players[about]["score"] == 0)
for i in range(g.COUNT):
    do(r, ids[1], "next", card=g.number)
    for me in ids.values():
        do(r, me, "answer", card=g.number, pick=1)
check("two of us ends", g.phase == "done")

for name, bank in (("rather", duo.content.RATHER), ("never", duo.content.NEVER)):
    r, c, ids = room(2)
    do(r, ids[1], "play", game=name)
    g = r.game
    do(r, ids[1], "pick", card=0, mine=0)
    check(name + ": a guess is needed with two", not g.picks)
    do(r, ids[1], "pick", card=0, mine=0, guess=1)
    check(name + ": picks hidden until both are in", "picks" not in r.view()["g"] and r.view(ids[2])["g"]["mine"] is None)
    do(r, ids[2], "pick", card=0, mine=1, guess=1)
    check(name + ": only the right guess scores", g.phase == "reveal" and r.players[1]["score"] == 1 and r.players[2]["score"] == 0)
    banned = g.question
    do(r, ids[2], "flag", card=0)
    check(name + ": a banned one is remembered", banned in r.memory.get("flagged") and g.number == 1)
    do(r, ids[2], "skip", card=1)
    check(name + ": skip moves on", g.number == 2 and g.phase == "answer")
    while g.phase != "done":
        do(r, ids[1], "skip", card=g.number)
    do(r, ids[1], "menu")
    do(r, ids[1], "play", game=name)
    check(name + ": new questions next time", len(r.memory.get(name)) == 11 and r.game.question != banned)
    check(name + ": bank is deep enough", len(bank) >= 50)
    r, c, ids = room(3)
    do(r, ids[1], "play", game=name)
    for i in ids.values():
        do(r, i, "pick", card=0, mine=0)
    check(name + ": three play without guessing", r.game.phase == "reveal")

r, c, ids = room(2)
check("the remote cannot start a game that needs more players", refused(lambda: r.tv_play("fishbowl")) and r.game is None)
r.tv_play("quiz")
check("the remote starts a game", r.game.name == "quiz")
r.tv_play("us")
check("the remote cannot replace a running game", r.game.name == "quiz")
r, c, ids = room(2)
c.t += 3600
check("phones that left do not count for the remote", refused(lambda: r.tv_play("quiz")))
r.tv_play(["quiz"])
check("junk from the remote is ignored", r.game is None)

check("search finds a name by any part", "Elephant Toothpaste" in [n for n, _ in duo.colours().search("toothpaste")])
check("an empty search shows the basics", len(duo.colours().search("")) == 24)
check("secrets are clear named colours", len(duo.secrets()) > 70 and all(n in colour.SECRETS for n, _ in duo.secrets()))

with tempfile.TemporaryDirectory() as d:
    m = party.Memory(d + "/played.json")
    m.add("starters", "a")
    check("what was played survives a restart", party.Memory(d + "/played.json").get("starters") == ["a"])

print("\n%s" % ("all party tests passed" if not fails else "%d failed" % fails))
sys.exit(1 if fails else 0)
