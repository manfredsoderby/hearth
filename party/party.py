"""Party games for the TV: phones join by QR code on the home network, one room, everything in memory and /data.

  GET  /             phone page        GET  /tv       TV page
  GET  /api/state    what one screen may see (a phone sends its secret id in X-Me)
  POST /api/join     {name, me?}       POST /api/act  {me, type, ...}
  GET  /status.json  {"active": bool}  (the TV's screensaver asks whether a party is on)
"""
import json
import os
import random
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import duo
import games
from games import Bad, clean

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8177
MAX_PLAYERS = 24
AWAY = 12          # seconds without a poll before a phone counts as away
ACTIVE = 180       # seconds without any phone before the party counts as over
COLOURS = ("#e8503a", "#2f7de1", "#2a9d5c", "#f2a60c", "#8e4ec6", "#e2559b", "#0f9d9a", "#8a5a36",
           "#5563d6", "#73901f", "#c0392b", "#46718a")


class Memory:
    """What has been played, so questions and puzzles do not come back. Kept in one small file when given a path."""

    def __init__(self, path=None):
        self.path, self.data = path, {}
        if path:
            try:
                with open(path) as f:
                    self.data = {k: list(v) for k, v in json.load(f).items()}
            except (OSError, ValueError, AttributeError, TypeError):
                pass

    def get(self, kind):
        return self.data.get(kind, [])

    def add(self, kind, item):
        have = self.data.setdefault(kind, [])
        if item in have:
            have.remove(item)          # most recently used goes last
        have.append(item)
        if not self.path:
            return
        try:
            with open(self.path + ".tmp", "w") as f:
                json.dump(self.data, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError as e:
            print("Could not save what was played: %s" % e, flush=True)


class Room:
    def __init__(self, now=time.monotonic, rng=None, memory=None):
        self.now, self.rng = now, rng or random.Random()
        self.memory = memory or Memory()
        self.lock = threading.Lock()
        self.players = {}          # n -> dict
        self.ids = {}              # secret id -> n
        self.next_n, self.host, self.game, self.link = 1, None, None, None

    def numbers(self):
        return list(self.players)

    def award(self, n, points):
        if n in self.players:
            self.players[n]["score"] += points

    def active(self):
        t = self.now()
        return any(t - p["seen"] < ACTIVE for p in self.players.values())

    def _away(self, n):
        return n not in self.players or self.now() - self.players[n]["seen"] >= AWAY

    def join(self, name, me=None):
        name = clean(name, 16)
        if not name:
            raise Bad("Type a name.")
        n = self.ids.get(me)
        if any(p["name"].lower() == name.lower() and k != n for k, p in self.players.items()):
            # a phone that lost its memory takes its old seat back once the old one has gone quiet
            old = next(k for k, p in self.players.items() if p["name"].lower() == name.lower())
            if n is not None or not self._away(old):
                raise Bad("That name is taken.")
            self.ids = {i: k for i, k in self.ids.items() if k != old}
            n = old
        if n is None:
            if len(self.players) >= MAX_PLAYERS:
                raise Bad("The room is full.")
            n, self.next_n = self.next_n, self.next_n + 1
            self.players[n] = {"name": name, "colour": COLOURS[(n - 1) % len(COLOURS)], "score": 0, "seen": self.now()}
            if self.game:
                self.game.add(n)
        me = secrets.token_hex(16)
        self.ids = {i: k for i, k in self.ids.items() if k != n}
        self.ids[me] = n
        self.players[n].update(name=name, seen=self.now())
        if self.host not in self.players:
            self.host = n
        return me

    def seen(self, me):
        n = self.ids.get(me)
        if n:
            self.players[n]["seen"] = self.now()
        return n

    def _remove(self, n):
        self.players.pop(n, None)
        self.ids = {i: k for i, k in self.ids.items() if k != n}
        if self.host == n:
            self.host = next(iter(self.players), None)
        if self.game:
            self.game.remove(n)
            if not self.players:
                self.game = None

    def act(self, me, data):
        n = self.seen(me)
        if not n:
            raise Bad("Join again.")
        kind = data.get("type")
        host = n == self.host
        if self.game:
            self.game.tick()
        if kind == "host" and self._away(self.host):
            self.host = n
        elif kind == "leave":
            self._remove(n)
        elif kind == "kick" and host and data.get("n") != n:
            self._remove(data.get("n"))
        elif kind == "play" and host:
            g = data.get("game")
            if g in games.LINKS:
                self.game, self.link = None, g
            elif g in games.GAMES:
                cls = games.GAMES[g]
                if len(self.players) < cls.minimum:
                    raise Bad("This one needs %d players." % cls.minimum)
                self.game, self.link = cls(self), None
        elif kind == "menu" and host:
            self.game, self.link = None, None
        elif kind == "reset" and host:
            for p in self.players.values():
                p["score"] = 0
        elif self.game and isinstance(kind, str):
            self.game.act(n, host, kind, data)

    def tv_play(self, game):
        """The TV remote starts a game from the menu; it can do nothing else."""
        cls = games.GAMES.get(game) if isinstance(game, str) else None
        if not cls or self.game or self.link:
            return
        if sum(not self._away(n) for n in self.players) < cls.minimum:
            raise Bad("%d players need to join on their phones first." % cls.minimum)
        self.game = cls(self)

    def view(self, me=None):
        n = self.seen(me) if me else None
        if self.game:
            self.game.tick()
        v = {"players": [{"n": k, "name": p["name"], "colour": p["colour"], "score": p["score"], "away": self._away(k)}
                         for k, p in self.players.items()],
             "host": self.host, "host_away": self._away(self.host),
             "games": [{"id": k, "min": g.minimum} for k, g in games.GAMES.items()] + [{"id": k, "min": 1} for k in games.LINKS],
             "game": self.game.name if self.game else None}
        if n:
            v["you"] = n
        if self.game:
            v["g"] = self.game.view(n)
        if self.link:
            v["link"] = {"id": self.link, "title": games.LINKS[self.link][0], "url": games.LINKS[self.link][1]}
        return v


def wifi_code(name, password):
    """The text a phone camera reads as "join this Wi-Fi"."""
    def esc(s):
        return "".join("\\" + c if c in '\\;,:"' else c for c in s)
    return "WIFI:T:%s;S:%s;P:%s;;" % ("WPA" if password else "nopass", esc(name), esc(password)) if name else ""


def handler(room, opts, www=os.path.join(HERE, "www")):
    files = {}
    for path, fn, ctype in (("/", "phone.html", "text/html; charset=utf-8"), ("/tv", "tv.html", "text/html; charset=utf-8"),
                            ("/qrcode.js", "qrcode.js", "text/javascript; charset=utf-8"),
                            ("/draw.js", "draw.js", "text/javascript; charset=utf-8")):
        with open(os.path.join(www, fn), "rb") as f:
            files[path] = (f.read(), ctype)
    for folder in ("art", "fonts"):
        for fn in os.listdir(os.path.join(www, folder)):
            kind = {".webp": "image/webp", ".woff2": "font/woff2"}.get(os.path.splitext(fn)[1])
            if kind:
                with open(os.path.join(www, folder, fn), "rb") as f:
                    files["/%s/%s" % (folder, fn)] = (f.read(), kind)
    public = clean(opts.get("public_url"), 200).rstrip("/")
    wifi = wifi_code(str(opts.get("wifi_name") or ""), str(opts.get("wifi_password") or ""))

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 20

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json", extra=()):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            # pictures and fonts are kept by the screen for an hour, so a redraw does not fetch them again
            self.send_header("Cache-Control", "max-age=3600" if ctype.startswith(("image/", "font/")) else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, val in extra:
                self.send_header(k, val)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            if url.path in files:
                self._send(200, *files[url.path])
            elif url.path == "/api/state":
                me = self.headers.get("X-Me")
                with room.lock:
                    v = room.view(me)
                # the address phones should open, as the TV itself reached us
                v["url"] = public or "http://" + clean(self.headers.get("Host"), 100)
                if wifi and not me:
                    v["wifi"] = wifi
                self._send(200, json.dumps(v))
            elif url.path == "/api/colours":
                # the list a phone searches while naming a colour; reads nothing of the game
                text = clean((urllib.parse.parse_qs(url.query).get("q") or [""])[0], 40)
                self._send(200, json.dumps({"colours": duo.colours().search(text)}))
            elif url.path == "/api/report":
                # which questions were marked bad and how much has been played; no names, no answers
                with room.lock:
                    mem = room.memory
                    v = {"flagged": mem.get("flagged"), "played": {k: len(mem.get(k)) for k in ("starters", "sets", "puzzles", "us", "rather", "never")}}
                self._send(200, json.dumps(v))
            elif url.path == "/status.json":
                # read by the screensaver page on another port of this hub; holds nothing personal
                with room.lock:
                    on = room.active()
                self._send(200, json.dumps({"active": on}), extra=[("Access-Control-Allow-Origin", "*")])
            else:
                self._send(404, "not found", "text/plain")

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 20000:
                    self.close_connection = True
                    raise ValueError
                data = json.loads(self.rfile.read(n))
                # a JSON body forces a browser preflight, so another website cannot post into the game
                if not isinstance(data, dict) or "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise ValueError
            except (ValueError, TypeError, RecursionError):
                self._send(400, json.dumps({"error": "bad request"}))
                return
            try:
                with room.lock:
                    if path == "/api/tvplay":
                        room.tv_play(data.get("game"))
                        out = {"ok": True}
                    elif path == "/api/join":
                        out = {"me": room.join(data.get("name"), data.get("me"))}
                    elif path == "/api/act":
                        room.act(data.get("me"), data)
                        out = {"ok": True}
                    else:
                        self._send(404, "not found", "text/plain")
                        return
            except Bad as e:
                self._send(409, json.dumps({"error": str(e)}))
                return
            except TypeError:          # a field of the wrong shape, e.g. a list where a number belongs
                self._send(400, json.dumps({"error": "bad request"}))
                return
            self._send(200, json.dumps(out))

    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # a phone that locks its screen drops the connection mid-answer; that is not a fault
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main():
    try:
        with open("/data/options.json") as f:
            opts = json.load(f)
    except (OSError, ValueError):
        opts = {}
    port = int(os.environ.get("PARTY_PORT", PORT))
    print("Party games on port %d" % port, flush=True)
    Server(("0.0.0.0", port), handler(Room(memory=Memory("/data/played.json")), opts)).serve_forever()


if __name__ == "__main__":
    main()
