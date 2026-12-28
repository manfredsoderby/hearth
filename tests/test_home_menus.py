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


srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(None, www="screensaver/www", menus=ss.HomeMenus(HA(), control=True)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
GOOD = {"Content-Type": "application/json", "X-Hearth-Tv": "1"}


def post(body, headers):
    try:
        return urllib.request.urlopen(urllib.request.Request(base + "/home/act", json.dumps(body).encode(), headers)).status
    except urllib.error.HTTPError as e:
        return e.code


lamp = {"action": "light", "entity": "light.corridor"}
assert post(lamp, GOOD) == 200 and calls == [("/api/services/light/toggle", {"entity_id": "light.corridor"})]
calls.clear()
assert post(lamp, {"Content-Type": "application/json"}) == 403                       # no header
assert post(lamp, {**GOOD, "Content-Type": "text/plain"}) == 403
assert post(lamp, {**GOOD, "Origin": "http://example.com"}) == 403                    # another site's page
assert post(lamp, {**GOOD, "Host": "rebind.example.com"}) == 403                      # another site's name pointed here
assert post({"action": "light", "entity": "switch.anything"}, GOOD) == 400
assert post({"action": "purifier_mode", "mode": "other"}, GOOD) == 400
assert post({"action": "restart"}, GOOD) == 400
assert not calls
srv.shutdown()

# what the app really runs: nothing switches, private lists are never read
closed = ss.HomeMenus(HA())
srv = ThreadingHTTPServer(("127.0.0.1", 0), ss.make_handler(None, www="screensaver/www", menus=closed))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
for body in (lamp, {"action": "lights_off"}, {"action": "purifier"}):
    assert post(body, GOOD) == 403
assert closed.view("lists") == {"locked": True} and closed.view("clock") == {"locked": True}
assert not calls
srv.shutdown()
print("home menus: all tests passed")
