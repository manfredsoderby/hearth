# The TV home menus: which requests may switch things. Run: python3 tests/test_home_menus.py   Exit 0 = pass.
import json, os, sys, threading, urllib.error, urllib.request
from http.server import ThreadingHTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "screensaver"))
import screensaver as ss

calls = []


class HA:
    def get(self, path, limit=0):
        return json.dumps({"state": "off", "attributes": {"preset_modes": ["auto"]}}).encode(), "application/json"

    def post(self, path, data, limit=0):
        calls.append((path, data))
        return b"{}", "application/json"


import tempfile
ss.INGRESS_PROXY = "127.0.0.1"                  # the test calls from here
tmp = tempfile.mkdtemp()
pairing = ss.TvPairing(tmp)


class Lib:
    def status(self):
        return {"key_set": False, "collection": "", "error": "", "photos": 0, "pings_waiting": 0, "last_refresh": 0}

    def public(self):
        return {"photos": []}


class Feed:
    def view(self):
        return {"sat": "idle", "reply": {"text": "private"}, "timers": [{"label": "Timer pasta", "due": 1}]}


srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(Lib(), www="screensaver/www", feed=Feed(), menus=ss.HomeMenus(HA()), pairing=pairing))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
GOOD = {"Content-Type": "application/json", "X-Hearth-Tv": "1"}


def call(path, data=None, headers={}):
    try:
        r = urllib.request.urlopen(urllib.request.Request(base + path, data, headers))
        return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, ""


def post(body, headers):
    return call("/home/act", json.dumps(body).encode(), headers)[0]


lamp = {"action": "light", "entity": "light.corridor"}
# unpaired: nothing switches, no private lists, no reply, no timer names
for body in (lamp, {"action": "lights_off"}, {"action": "purifier"}):
    assert post(body, GOOD) == 403
assert post(lamp, {**GOOD, "X-Hearth-Tv-Key": "guess"}) == 403
assert json.loads(call("/home/menu/lists")[1]) == {"locked": True}
feed = json.loads(call("/allegra.json")[1])
assert "reply" not in feed and feed["timers"][0]["label"] == "Timer"
assert not calls
# pairing: the TV gets a key and a code; only the sidebar page can confirm it
start = json.loads(call("/pair/start", b"", {"X-Hearth-Tv": "1"})[1])
assert call("/pair/start", b"")[0] == 403
assert call("/pair/confirm", start["code"].encode())[0] == 403
ss.INGRESS_PROXY = "172.30.32.2"
assert call("/pair/confirm", start["code"].encode(), {"X-Ingress-Path": "/faked"})[0] == 403
ss.INGRESS_PROXY = "127.0.0.1"
assert not pairing.paired(start["key"])
assert "Pair the TV" in call("/", headers={"X-Ingress-Path": "/x"})[1] and "Pair the TV" not in call("/")[1]
assert call("/pair/confirm", start["code"].encode(), {"X-Ingress-Path": "/x"})[0] == 200
mine = {**GOOD, "X-Hearth-Tv-Key": start["key"]}
assert post(lamp, mine) == 200 and calls == [("/api/services/light/toggle", {"entity_id": "light.corridor"})]
assert "reply" in json.loads(call("/allegra.json", headers=mine)[1])
assert ss.TvPairing(tmp).paired(start["key"]) and start["key"] not in open(tmp + "/tv-keys.json").read()
calls.clear()
assert post(lamp, {**mine, "Content-Type": "text/plain"}) == 403
assert post(lamp, {**mine, "Origin": "http://example.com"}) == 403                    # another site's page
assert post(lamp, {**mine, "Host": "rebind.example.com"}) == 403                      # another site's name pointed here
assert post({"action": "light", "entity": "switch.anything"}, mine) == 400
assert post({"action": "purifier_mode", "mode": "other"}, mine) == 400
assert not calls
srv.shutdown()
print("home menus: all tests passed")
