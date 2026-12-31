"""Front page: Allegra's page, served inside Home Assistant (ingress, so every visitor is logged in to Home Assistant).

The page never gets a Home Assistant token. This app talks to Home Assistant and gives the page a small, fixed set of things:
  GET  api/state    the satellite, the mute switch, the lights, the alarm flag
  GET  api/events   a live stream of changes to those entities and of finished requests (voice or typed)
  POST api/say      send text to the same pipeline as the voice (same agent, same prefer-local rule)
  POST api/light    on, off or toggle one of the listed lights (or a lamp inside a listed group)
  POST api/lights_off  switch off all listed lights
  POST api/alarm_stop  stop a ringing alarm
  POST api/fan      on, off or a preset for the listed air purifier
  GET  api/lists    the items of the listed to-do lists (shopping, reminders, notes, alarms), read when the page asks
  GET  api/forecast the daily forecast of the listed weather entity, read when the page asks (no timer)
  GET  api/timers   the running timers from the Timers app, read when the page asks
  POST api/music    play/pause, next, previous, volume on the listed music players (same choice of player as by voice)
  GET/PUT api/buttons  the logged-in person's own buttons on the canvas (kept on the hub per Home Assistant user)
  GET  api/doodles  the special days that have a painting (from www/doodles and /share/frontpage/doodles)
Every finished request carries a badge: handled locally (no Claude, no cost) or by Claude.
The Lights menu's paintings are in www/art. Allegra's pictures are not in the public repository; they are read from /share/frontpage/img.
"""
import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

import aiohttp
from aiohttp import web

log = logging.getLogger("frontpage")
WWW = Path(__file__).with_name("www")


ALARM = "input_boolean.alarm_ringing"


def shape_run(events, source):
    """One finished request from a pipeline run's events: words, who handled it, the reply, how long the intent took."""
    out = {"source": source, "text": "", "local": None, "reply": "", "ms": None, "at": None, "conversation_id": None}
    t_start = None
    for e in events:
        data, typ = e.get("data") or {}, e.get("type")
        if typ == "stt-end":
            out["text"] = ((data.get("stt_output") or {}).get("text") or out["text"]).strip()
        elif typ == "intent-start":
            out["text"] = out["text"] or str(data.get("intent_input") or "").strip()
            t_start = e.get("timestamp")
        elif typ == "intent-end":
            out["local"] = bool(data.get("processed_locally"))
            resp = (data.get("intent_output") or {}).get("response") or {}
            out["reply"] = (((resp.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
            out["conversation_id"] = (data.get("intent_output") or {}).get("conversation_id")
            out["at"] = e.get("timestamp")
            if t_start and e.get("timestamp"):
                out["ms"] = max(0, round((_ts(e["timestamp"]) - _ts(t_start)) * 1000))
    return out if out["local"] is not None else None


def _ts(s):
    from datetime import datetime
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


class Hub:
    """One websocket to Home Assistant: commands and subscriptions."""

    def __init__(self, session, token, ws_url):
        self.session, self.token, self.ws_url = session, token, ws_url
        self.ws, self.msg_id, self.pending, self.handlers, self.reader = None, 0, {}, {}, None

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30)
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_required":
            raise ConnectionError("unexpected greeting")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")
        self.pending, self.handlers = {}, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                for item in data if isinstance(data, list) else [data]:
                    mid = item.get("id")
                    if item.get("type") == "result" and mid in self.pending:
                        self.pending.pop(mid).set_result(item)
                    elif item.get("type") == "event" and mid in self.handlers:
                        asyncio.create_task(self._handle(self.handlers[mid], item.get("event") or {}))
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed"))
            self.pending = {}

    @staticmethod
    async def _handle(handler, event):
        try:
            await handler(event)
        except Exception as e:
            log.warning("Event handling failed: %s", e)

    async def command(self, ctype, handler=None, timeout=30, **fields):
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        if handler:
            self.handlers[mid] = handler
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, timeout)
        if not res.get("success"):
            self.handlers.pop(mid, None)
            raise RuntimeError(f"{ctype}: {(res.get('error') or {}).get('message')}")
        return res.get("result")

    async def wait_closed(self):
        if self.reader:
            await self.reader

    async def close(self):
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()


ATTR_KEEP = ("temperature", "temperature_unit", "preset_mode", "preset_modes", "unit_of_measurement",
             "sweden", "alerts", "police", "updated", "feeds_ok",
             "media_title", "media_artist", "volume_level",
             "brightness", "color_temp_kelvin", "min_color_temp_kelvin", "max_color_temp_kelvin", "effect", "effect_list")


def shape_state(s):
    """What the page may see of one entity: state, name and a few harmless attributes."""
    a = s.get("attributes") or {}
    return {"state": s.get("state"), "name": a.get("friendly_name", s.get("entity_id")),
            "attrs": {k: a[k] for k in ATTR_KEEP if k in a}}


BUTTON_RE = re.compile(r"^(light|fan|list|weather|news|ask|music|timers|party|lights|cat):[A-Za-z0-9_.' ?!,-]{0,120}$")


class Buttons:
    """Each person's canvas buttons, keyed by the Home Assistant user id that ingress sends (X-Remote-User-Id)."""

    def __init__(self, path):
        self.path = Path(path)
        try:
            self.data = json.loads(self.path.read_text())
        except Exception:
            self.data = {}

    def get(self, user):
        return list(self.data.get(user, []))

    def has(self, user):
        return user in self.data

    def put(self, user, items):
        if not isinstance(items, list) or len(items) > 40:
            raise ValueError("at most 40 buttons")
        clean = []
        for i in items:
            if not isinstance(i, str) or not BUTTON_RE.match(i):
                raise ValueError("bad button")
            if i not in clean:
                clean.append(i)
        self.data[user] = clean
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data))
        tmp.replace(self.path)
        return clean


DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DOODLE_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}\.(webp|png|jpg)$")


def read_doodles(folders):
    """The paintings for special days: each folder may hold captions.json, a list of {date, to?, caption, file?}.
    A day is listed only when its painting is there. A later folder wins over an earlier one for the same day."""
    found = {}
    for folder in folders:
        folder = Path(folder)
        try:
            entries = json.loads((folder / "captions.json").read_text(encoding="utf-8"))
            entries = entries if isinstance(entries, list) else []
        except FileNotFoundError:
            continue
        except Exception as e:
            log.warning("Could not read %s: %s", folder / "captions.json", e)
            continue
        for d in entries:
            if not isinstance(d, dict):
                continue
            start, end = str(d.get("date") or ""), str(d.get("to") or d.get("date") or "")
            names = [str(d["file"])] if d.get("file") else [start + ext for ext in (".webp", ".png", ".jpg")]
            name = next((n for n in names if DOODLE_RE.match(n) and (folder / n).is_file()), None)
            if DAY_RE.match(start) and DAY_RE.match(end) and name:
                found[(start, end)] = {"from": start, "to": end, "caption": str(d.get("caption") or "")[:120], "src": "doodle/" + name}
    return [found[k] for k in sorted(found)]


class Front:
    def __init__(self, hub, satellite, lights, mute, extra, img_dir, fan=None, weather=None, sensors=(), lists=(), buttons=None,
                 music=(), timers_url=None, party_port=0, fetch=None, doodle_dirs=None):
        self.doodle_dirs = [Path(d) for d in (doodle_dirs or [WWW / "doodles", "/share/frontpage/doodles"])]
        self.hub, self.satellite, self.lights, self.mute, self.img_dir = hub, satellite, list(lights), mute, Path(img_dir)
        self.fan, self.weather, self.sensors, self.lists = fan, weather, list(sensors), list(lists)
        self.music, self.timers_url, self.party_port = list(music), timers_url, party_port
        self.groups = {}   # a listed light that is a group -> its member lamps, which may then be set one by one
        self.fetch = fetch or self._fetch_json
        self.watch = {satellite, mute, *self.lights, *extra, *self.sensors, *self.lists, *self.music, *(x for x in (fan, weather) if x)}
        self.forecast_cache = (None, 0.0)
        self.buttons = buttons or Buttons("/data/buttons.json")
        self.states = {}
        self.listeners = set()
        self.last_run_id = None
        self.pipeline = (None, 0.0)
        self.typed_conversation = (None, 0.0)

    def push(self, kind, data):
        for q in list(self.listeners):
            q.put_nowait((kind, data))

    def snapshot(self):
        return {"states": {k: v for k, v in self.states.items()}, "lights": self.lights, "groups": self.groups, "satellite": self.satellite, "mute": self.mute,
                "fan": self.fan, "weather": self.weather, "sensors": self.sensors, "lists": self.lists,
                "music": self.music, "party_port": self.party_port, "timers": bool(self.timers_url)}

    # -- Home Assistant side --------------------------------------------------
    async def on_event(self, event):
        """A change of one watched entity (Home Assistant filters; a state trigger's event)."""
        trig = (event.get("variables") or {}).get("trigger") or {}
        new = trig.get("to_state")
        eid = (new or {}).get("entity_id") or trig.get("entity_id")
        if eid not in self.watch or not new:
            return
        old = self.states.get(eid, {}).get("state")
        found = self.members_of(new) if eid in self.lights else []
        if found and found != self.groups.get(eid):   # a group that loaded late or was changed: read it all again
            asyncio.create_task(self.hub.close())
        self.states[eid] = shape_state(new)
        self.push("state", {"entity": eid, **self.states[eid]})
        # an answer to a request always follows "processing"; announcements (an alarm ringing) do not
        alarm = self.states.get("input_boolean.alarm_ringing", {}).get("state") == "on"
        if eid == self.satellite and new["state"] == "responding" and old == "processing" and not alarm:
            asyncio.create_task(self.voice_run())

    @staticmethod
    def members_of(s):
        return [m for m in (s.get("attributes") or {}).get("entity_id") or [] if isinstance(m, str) and m.startswith("light.")]

    def read_groups(self, states):
        by_id = {s["entity_id"]: s for s in states}
        self.groups = {g: m for g in self.lights if (m := self.members_of(by_id.get(g, {})))}
        self.watch |= {x for m in self.groups.values() for x in m}

    def allowed(self, entity):
        return entity in self.lights or any(entity in m for m in self.groups.values())

    async def preferred_pipeline(self):
        pid, at = self.pipeline
        if pid and time.time() - at < 60:
            return pid
        res = await self.hub.command("assist_pipeline/pipeline/list")
        self.pipeline = (res["preferred_pipeline"], time.time())
        return self.pipeline[0]

    async def voice_run(self):
        """The satellite started speaking: its pipeline run has its intent result already."""
        await asyncio.sleep(0.4)
        try:
            pid = await self.preferred_pipeline()
            runs = (await self.hub.command("assist_pipeline/pipeline_debug/list", pipeline_id=pid)).get("pipeline_runs") or []
            if not runs:
                return
            rid = runs[-1]["pipeline_run_id"]
            if rid == self.last_run_id:
                return
            ev = (await self.hub.command("assist_pipeline/pipeline_debug/get", pipeline_id=pid, pipeline_run_id=rid)).get("events") or []
            shaped = shape_run(ev, "voice")
            if shaped:
                self.last_run_id = rid
                self.push("run", shaped)
        except Exception as e:
            log.warning("Could not read the voice run: %s", e)

    async def say(self, text):
        pid = await self.preferred_pipeline()
        cid, at = self.typed_conversation
        fields = {"start_stage": "intent", "end_stage": "intent", "input": {"text": text}, "pipeline": pid}
        if cid and time.time() - at < 300:
            fields["conversation_id"] = cid
        events, done = [], asyncio.Event()

        async def handler(event):
            events.append(event)
            if event.get("type") in ("run-end", "error"):
                done.set()

        await self.hub.command("assist_pipeline/run", handler=handler, **fields)
        await asyncio.wait_for(done.wait(), 60)
        shaped = shape_run(events, "typed") or {"source": "typed", "text": text, "local": None, "reply": "", "ms": None, "at": None}
        if shaped.get("conversation_id"):
            self.typed_conversation = (shaped["conversation_id"], time.time())
        self.push("run", shaped)
        return shaped

    async def light(self, entity, action):
        if not self.allowed(entity):
            raise web.HTTPForbidden(text="not a listed light")
        service = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]
        await self.hub.command("call_service", domain="light", service=service, service_data={"entity_id": entity})

    async def light_set(self, entities, brightness=None, kelvin=None, effect=None):
        """Brightness (1-100 %), white temperature or a scene, for one or several of the listed lights. Turns them on."""
        if not isinstance(entities, list) or not entities or any(not self.allowed(e) for e in entities):
            raise web.HTTPForbidden(text="not a listed light")
        number = lambda v: isinstance(v, int) and not isinstance(v, bool)
        data = {}
        if brightness is not None:
            if not number(brightness) or not 1 <= brightness <= 100:
                raise web.HTTPBadRequest(text="brightness")
            data["brightness_pct"] = brightness
        attrs = [(self.states.get(e) or {}).get("attrs") or {} for e in entities]
        if kelvin is not None:
            if not number(kelvin):
                raise web.HTTPBadRequest(text="kelvin")
            low = max([a.get("min_color_temp_kelvin") or 2000 for a in attrs])
            high = min([a.get("max_color_temp_kelvin") or 6500 for a in attrs])
            data["color_temp_kelvin"] = max(low, min(high, kelvin))
        if effect is not None:
            if not all(effect in (a.get("effect_list") or []) for a in attrs):
                raise web.HTTPBadRequest(text="scene")
            data["effect"] = effect
        if not data:
            raise web.HTTPBadRequest(text="nothing to set")
        await self.hub.command("call_service", domain="light", service="turn_on", service_data={"entity_id": entities, **data})

    async def lights_off(self):
        await self.hub.command("call_service", domain="light", service="turn_off", service_data={"entity_id": self.lights})

    async def alarm_stop(self):
        """What silences a ringing alarm: the ringing automation repeats only while this flag is on."""
        await self.hub.command("call_service", domain="input_boolean", service="turn_off", service_data={"entity_id": ALARM})

    async def fan_action(self, action, preset=None):
        if not self.fan:
            raise web.HTTPForbidden(text="no purifier listed")
        if action == "preset":
            modes = (self.states.get(self.fan, {}).get("attrs") or {}).get("preset_modes") or []
            if preset not in modes:
                raise web.HTTPBadRequest(text="preset")
            data = {"entity_id": self.fan, "preset_mode": preset}
            await self.hub.command("call_service", domain="fan", service="set_preset_mode", service_data=data)
            return
        service = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}[action]
        await self.hub.command("call_service", domain="fan", service=service, service_data={"entity_id": self.fan})

    async def read_lists(self):
        out = {}
        for eid in self.lists:
            try:
                res = await self.hub.command("todo/item/list", entity_id=eid)
                items = [{"summary": i.get("summary", ""), "status": i.get("status"), "due": i.get("due"),
                          "description": i.get("description")} for i in (res or {}).get("items", [])]
            except Exception as e:
                log.warning("Could not read %s: %s", eid, e)
                items = None
            out[eid] = {"name": self.states.get(eid, {}).get("name", eid), "items": items}
        return out

    async def read_forecast(self):
        """Daily forecast, read on request; kept 10 minutes so a page reload does not ask again."""
        data, at = self.forecast_cache
        if data is not None and time.time() - at < 600:
            return data
        if not self.weather:
            return []
        res = await self.hub.command("call_service", domain="weather", service="get_forecasts",
                                     service_data={"entity_id": self.weather, "type": "daily"}, return_response=True)
        days = (((res or {}).get("response") or {}).get(self.weather) or {}).get("forecast") or []
        keep = ("datetime", "condition", "temperature", "templow", "precipitation", "precipitation_probability", "wind_speed")
        data = [{k: d.get(k) for k in keep} for d in days[:5]]
        self.forecast_cache = (data, time.time())
        return data

    async def _fetch_json(self, url):
        async with self.hub.session.get(url, timeout=aiohttp.ClientTimeout(total=4)) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def read_timers(self):
        """Running timers from the Timers app: name and seconds left. None = the app did not answer."""
        if not self.timers_url:
            return []
        try:
            running = (await self.fetch(self.timers_url)).get("running") or []
            return [{"name": str(r.get("name") or "")[:30], "seconds_left": max(0, int(float(r.get("seconds_left"))))} for r in running][:20]
        except Exception as e:
            log.warning("Timers not read: %s", e)
            return None

    def music_target(self):
        """The first listed player (the Voice speaker), unless it is silent and another listed one is playing."""
        if not self.music:
            raise web.HTTPForbidden(text="no music player listed")
        state = lambda e: self.states.get(e, {}).get("state")
        if state(self.music[0]) not in ("playing", "paused"):
            for other in self.music[1:]:
                if state(other) == "playing":
                    return other
        return self.music[0]

    async def music_action(self, action):
        target = self.music_target()   # volume goes to the same player as play and pause
        if action in ("up", "down"):
            now = (self.states.get(target, {}).get("attrs") or {}).get("volume_level")
            if now is None and target != self.music[0]:
                raise web.HTTPBadRequest(text="this player has no volume to set")
            level = 0.5 if now is None else float(now)
            level = min(0.9, max(0.0, round(level + (0.1 if action == "up" else -0.1), 2)))
            await self.hub.command("call_service", domain="media_player", service="volume_set", service_data={"entity_id": target, "volume_level": level})
            return
        service = {"playpause": "media_play_pause", "next": "media_next_track", "previous": "media_previous_track"}[action]
        await self.hub.command("call_service", domain="media_player", service=service, service_data={"entity_id": target})

    async def session(self):
        await self.hub.connect()
        res = await self.hub.command("get_states")
        self.read_groups(res)
        self.states = {s["entity_id"]: shape_state(s) for s in res if s["entity_id"] in self.watch}
        await self.hub.command("subscribe_trigger", handler=self.on_event, trigger={"platform": "state", "entity_id": sorted(self.watch)})
        log.info("Connected; %d entities watched", len(self.states))
        self.push("hello", self.snapshot())
        await self.hub.wait_closed()


def make_app(front):
    routes = web.RouteTableDef()
    no_cache = {"Cache-Control": "no-store"}

    @routes.get("/")
    async def index(_):
        return web.FileResponse(WWW / "index.html", headers=no_cache)

    @routes.get("/fonts/{name}")
    async def font(request):
        path = WWW / "fonts" / Path(request.match_info["name"]).name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "max-age=86400"})

    @routes.get("/lights.{ext:js|css}")
    async def lights_files(request):
        return web.FileResponse(WWW / ("lights." + request.match_info["ext"]), headers=no_cache)

    @routes.get("/art/{name}")
    async def panel_art(request):
        path = WWW / "art" / Path(request.match_info["name"]).name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "max-age=3600"})

    @routes.get("/api/doodles")
    async def doodles(_):
        return web.json_response({"doodles": read_doodles(front.doodle_dirs)}, headers=no_cache)

    @routes.get("/doodle/{name}")
    async def doodle(request):
        name = request.match_info["name"]
        if DOODLE_RE.match(name):
            for folder in reversed(front.doodle_dirs):
                if (folder / name).is_file():
                    return web.FileResponse(folder / name, headers={"Cache-Control": "max-age=3600"})
        raise web.HTTPNotFound()

    @routes.get("/img/{name}")
    async def img(request):
        name = request.match_info["name"]
        path = (front.img_dir / name).resolve()
        if front.img_dir.resolve() not in path.parents or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "max-age=3600"})

    @routes.get("/api/state")
    async def state(_):
        return web.json_response(front.snapshot(), headers=no_cache)

    @routes.get("/api/art")
    async def art(_):
        names = sorted(p.name for p in front.img_dir.glob("*.webp")) if front.img_dir.is_dir() else []
        return web.json_response({"folder": str(front.img_dir), "files": names}, headers=no_cache)

    @routes.get("/api/events")
    async def events(request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        q = asyncio.Queue()
        front.listeners.add(q)
        try:
            await resp.write(f"event: hello\ndata: {json.dumps(front.snapshot())}\n\n".encode())
            while True:
                try:
                    kind, data = await asyncio.wait_for(q.get(), 20)
                    await resp.write(f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode())
                except asyncio.TimeoutError:
                    await resp.write(b": keep-alive\n\n")
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            front.listeners.discard(q)
        return resp

    @routes.post("/api/say")
    async def say(request):
        body = await request.json()
        text = str(body.get("text") or "").strip()[:500]
        if not text:
            raise web.HTTPBadRequest(text="empty")
        try:
            return web.json_response(await front.say(text))
        except Exception as e:
            log.warning("say failed: %s", e)
            raise web.HTTPBadGateway(text=str(e))

    @routes.post("/api/light")
    async def light(request):
        body = await request.json()
        if body.get("action") not in ("on", "off", "toggle"):
            raise web.HTTPBadRequest(text="action")
        await front.light(str(body.get("entity")), body["action"])
        return web.json_response({"ok": True})

    @routes.post("/api/light_set")
    async def light_set(request):
        body = await request.json()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest(text="body")
        await front.light_set(body.get("entities"), body.get("brightness"), body.get("kelvin"), body.get("effect"))
        return web.json_response({"ok": True})

    @routes.post("/api/lights_off")
    async def lights_off(_):
        await front.lights_off()
        return web.json_response({"ok": True})

    @routes.post("/api/alarm_stop")
    async def alarm_stop(request):
        if request.content_type != "application/json":   # another site cannot send this type without being allowed to
            raise web.HTTPBadRequest(text="body")
        await front.alarm_stop()
        return web.json_response({"ok": True})

    @routes.post("/api/fan")
    async def fan(request):
        body = await request.json()
        if body.get("action") not in ("on", "off", "toggle", "preset"):
            raise web.HTTPBadRequest(text="action")
        await front.fan_action(body["action"], body.get("preset"))
        return web.json_response({"ok": True})

    def user_of(request):
        return request.headers.get("X-Remote-User-Id") or "default"

    @routes.get("/api/buttons")
    async def buttons_get(request):
        return web.json_response({"buttons": front.buttons.get(user_of(request)), "set": front.buttons.has(user_of(request)),
                                  "name": request.headers.get("X-Remote-User-Display-Name") or ""}, headers=no_cache)

    @routes.put("/api/buttons")
    async def buttons_put(request):
        body = await request.json()
        try:
            return web.json_response({"buttons": front.buttons.put(user_of(request), body.get("buttons"))})
        except ValueError as e:
            raise web.HTTPBadRequest(text=str(e))

    @routes.get("/api/lists")
    async def lists(_):
        return web.json_response(await front.read_lists(), headers=no_cache)

    @routes.get("/api/forecast")
    async def forecast(_):
        try:
            return web.json_response({"days": await front.read_forecast()}, headers=no_cache)
        except Exception as e:
            log.warning("forecast failed: %s", e)
            return web.json_response({"days": [], "error": str(e)}, headers=no_cache)

    @routes.get("/api/timers")
    async def timers(_):
        return web.json_response({"running": await front.read_timers()}, headers=no_cache)

    @routes.post("/api/music")
    async def music(request):
        body = await request.json()
        if body.get("action") not in ("playpause", "next", "previous", "up", "down"):
            raise web.HTTPBadRequest(text="action")
        await front.music_action(body["action"])
        return web.json_response({"ok": True})

    app = web.Application()
    app.add_routes(routes)
    return app


async def amain():
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    satellite = os.environ.get("SATELLITE") or "assist_satellite.home_assistant_voice_0ad65f_assist_satellite"
    mute = os.environ.get("MUTE") or "switch.home_assistant_voice_0ad65f_mute"
    lights = [x for x in re.split(r"[\s,\[\]\"]+", os.environ.get("LIGHTS") or "") if x]
    img_dir = os.environ.get("IMG_DIR") or "/share/frontpage/img"
    split = lambda v: [x for x in re.split(r"[\s,\[\]\"]+", v or "") if x and x != "null"]
    env = lambda k: "" if os.environ.get(k, "") in ("", "null") else os.environ[k]  # bashio prints "null" for an option the old settings lack
    fan = env("PURIFIER") or "fan.living_room_air_purifier"
    weather = env("WEATHER") or "weather.smhi"
    sensors = split(os.environ.get("SENSORS")) or ["sensor.living_room_air_purifier_pm2_5", "sensor.living_room_air_purifier_filter_remaining", "sensor.allegra_news"]
    lists = split(os.environ.get("LISTS")) or ["todo.alarms", "todo.reminders", "todo.shopping_list", "todo.wanted_features"]
    music = split(os.environ.get("MUSIC")) or ["media_player.home_assistant_voice_0ad65f", "media_player.spotify_gorillagod56"]
    timers_url = env("TIMERS_URL") or "http://local-timers:8099/api/timers"
    party_port = int(env("PARTY_PORT") or 8177)
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token, os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        front = Front(hub, satellite, lights, mute, [ALARM, "sensor.allegra_context"], img_dir,
                      fan=fan, weather=weather, sensors=sensors, lists=lists,
                      music=music, timers_url=timers_url, party_port=party_port)
        runner = web.AppRunner(make_app(front))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT") or 8099)).start()
        delay = 5
        while True:
            try:
                await front.session()
                delay = 5
            except Exception as e:
                log.warning("Connection lost (%s); retrying in %d s", e, delay)
            await hub.close()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())


if __name__ == "__main__":
    main()
