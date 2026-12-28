"""A fake hub for the browser test of the TV home page: python tests/fake_hub.py PORT. Serves the real page and handler with canned data."""
import json, sys, time
from http.server import ThreadingHTTPServer
sys.path.insert(0, "screensaver")
import screensaver as ss

class Lib:
    photos = []
    def public(self): return {"photos": [], "settings": {}}
    def status(self): return {}
class Feed:
    def __init__(self): self.bus = ss.EventBus(); self.t0 = None
    def view(self):
        if self.t0 is None: self.t0 = time.time()
        # a "Timer quick" that runs out 5 s after the page first asked, and is kept 60 s like the real hub does
        late = time.time() - self.t0 > 7
        v = {"sat": "idle", "mute": "off", "alarm": "off", "music": "idle", "timers": ([{"label": "Timer quick", "due": self.t0 + 5}] if __import__("os").environ.get("FAKE_TIMER", "1") == "1" else []), "night": float(__import__("os").environ.get("FAKE_NIGHT", "0")), "at": time.time(), "events": []}
        if late: v["reply"] = {"seq": 1, "text": "Mozart wrote The Magic Flute in 1791.", "ago": 1}
        return v
    def set_reply(self, t): return True
class Stats:
    def view(self): return {"rows": [{"kind": "Temperature", "name": "Living room", "value": 21.5, "unit": "\u00b0C", "at": time.time() - 600},
                                      {"kind": "CO2", "name": "Living room", "value": 812.0, "unit": "ppm", "at": time.time() - 300}], "at": time.time()}
class HA:
    on = set()
    def get(self, path, limit=0):
        eid = path.rsplit("/", 1)[-1]
        attrs = {"friendly_name": {"light.wiz_tunable_white_482464": "Kitchen ceiling lamp", "light.wiz_tunable_white_3c46c2": "Living room ceiling lamp", "light.corridor": "Corridor ceiling lamp", "light.bedroom_ceiling_lamp": "Bedroom ceiling lamp"}.get(eid, eid),
                 "preset_mode": "auto", "preset_modes": ["auto", "sleep", "turbo"], "temperature": 4, "unit_of_measurement": "%", "sweden": "Example headline from the fake hub."}
        return json.dumps({"state": "on" if eid in self.on else "off" if eid.startswith(("light.", "fan.")) else "cloudy", "attributes": attrs}).encode(), "application/json"
    def post(self, path, data, limit=0):
        if "toggle" in path: self.on ^= {data["entity_id"]}
        res = {"service_response": {"todo.alarms": {"items": []}, "todo.shopping_list": {"items": [{"summary": "Milk"}]},
               "weather.smhi": {"forecast": [{"datetime": "2026-12-2%dT11:00:00+00:00" % d, "condition": "cloudy", "temperature": 3} for d in (8, 9)]}}}
        return json.dumps(res).encode(), "application/json"
srv = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), ss.make_handler(Lib(), www="screensaver/www", feed=Feed(), stats=Stats(), menus=ss.HomeMenus(HA(), control=__import__("os").environ.get("FAKE_CONTROL", "0") == "1"), allegra_page=(sys.argv[2] if len(sys.argv) > 2 else None)))
srv.serve_forever()
