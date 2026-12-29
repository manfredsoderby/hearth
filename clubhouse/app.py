"""Clubhouse: the household's own page served on the hub, sharing one shopping list with Allegra.

The page and its data are imported once into the app's private storage; neither is part of this repository.
The page is reached only through Home Assistant (ingress, so behind its login). shim.js gives the page the same
storage calls it was written for. The page's `items` and Home Assistant's shopping list are kept in step.
"""
import asyncio
import base64
import copy
import json
import logging
import os
import re
import secrets
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

from login import COOKIE, SESSION_S, Auth
from tunnel import Tunnel

log = logging.getLogger("clubhouse")

HERE = Path(__file__).resolve().parent
NAME_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,80}")
PART_RE = re.compile(r"[^/]{1,200}")
SPEAKER = "sensor.voice_id_speaker"
POLL_S = 10
PUBLIC_PORT = 8100


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def key(name):
    return " ".join(str(name).split()).lower()


def item_id(name):
    """The same id the page makes for an item name."""
    n = str(name).strip().lower()
    h = 0
    for c in n:
        h = (h * 31 + ord(c)) % 2 ** 32
    plain = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFD", n))
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40] or "item"
    digits, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if not h:
            return f"{slug}-{out}"


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        (self.folder / "assets").mkdir(parents=True, exist_ok=True)
        self.site = self.folder / "site"
        self.file = self.folder / "db.json"
        try:
            self.d = json.loads(self.file.read_text())
        except FileNotFoundError:          # a damaged file must stop the app, not be overwritten
            self.d = {"rev": 1, "db": {}, "synced": []}

    @property
    def ready(self):
        return (self.site / "index.html").exists()

    def save(self, changed=True):
        if changed:
            self.d["rev"] += 1
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False))
        tmp.replace(self.file)

    def col(self, name):
        return self.d["db"].setdefault(name, {})

    def write(self, op, collection, ident, data):
        if not PART_RE.fullmatch(collection or ""):
            raise ValueError("collection")
        col = self.col(collection)
        if op == "add":
            ident = secrets.token_hex(10)
        if not PART_RE.fullmatch(ident or ""):
            raise ValueError("id")
        if op == "delete":
            col.pop(ident, None)
        elif not isinstance(data, dict):
            raise ValueError("data")
        elif op == "update":
            if ident not in col:
                raise KeyError(ident)
            col[ident].update(data)
        elif op in ("set", "add"):
            col[ident] = data
        else:
            raise ValueError("op")
        self.save()
        return ident

    def import_bundle(self, bundle):
        files, db = bundle["files"], bundle["db"]
        if "index.html" not in files or not all(NAME_RE.fullmatch(n) for n in files) or not isinstance(db, dict):
            raise ValueError("not a Clubhouse file")
        self.site.mkdir(exist_ok=True)
        for name, content in sorted(files.items(), key=lambda f: f[0] == "index.html"):
            (self.site / name).write_bytes(base64.b64decode(content))     # index.html last: it marks "ready"
        self.d.update(db=db, synced=[])
        self.save()

    # -- the shopping list --------------------------------------------------------------------------------------
    def open_items(self):
        return {key(v["name"]): v["name"] for v in self.col("items").values() if v.get("name") and not v.get("done")}

    def put_open(self, name, who):
        """An item said to Allegra or added in Home Assistant appears on the page."""
        items = self.col("items")
        ident = next((i for i, v in items.items() if key(v.get("name", "")) == key(name)), item_id(name))
        old = items.get(ident, {})
        people = self.col("config").get("people", {})
        by = next((p for p, n in people.items() if who and str(n).lower() == who.lower()), "a")
        items[ident] = {"name": old.get("name") or name, "prio": old.get("prio") or "out", "done": False,
                        "addedBy": by, "addedAt": now_iso(), "timesAdded": old.get("timesAdded", 0) + 1,
                        "doneAt": None, "doneBy": None, "omar": bool(old.get("omar"))}

    def put_done(self, name):
        for v in self.col("items").values():
            if key(v.get("name", "")) == key(name) and not v.get("done"):
                v.update(done=True, doneAt=now_iso(), doneBy=None)


def merge(store, hub, settled, who=""):
    """Bring the page and Home Assistant into step. hub: {key: (uid, name)} of open items; settled: keys seen
    twice (so an item still being split is left alone). Returns (names to add to the hub, uids to tick off)."""
    synced, page = set(store.d["synced"]), store.open_items()
    add, tick, keep, changed = [], [], set(), False
    for k in synced | set(hub) | set(page):
        if k in synced:
            if k in hub and k in page:
                keep.add(k)
            elif k in page:                 # ticked off or removed in Home Assistant
                store.put_done(page[k])
                changed = True
            elif k in hub:                  # bought or removed on the page
                tick.append(hub[k][0])
        elif k in hub and k in page:
            keep.add(k)
        elif k in page:
            add.append(page[k])
        elif k in settled:
            store.put_open(hub[k][1], who)
            keep.add(k)
            changed = True
    new = sorted(keep)
    if changed or new != store.d["synced"]:
        store.d["synced"] = new
        store.save(changed)
    return add, tick


class Hub:
    def __init__(self, store, session, base, token, entity):
        self.store, self.session, self.base, self.entity = store, session, base, entity
        self.head, self.seen = {"Authorization": f"Bearer {token}"}, set()

    async def call(self, service, data, reply=False):
        url = f"{self.base}/services/{service}" + ("?return_response" if reply else "")
        async with self.session.post(url, headers=self.head, json=data) as r:
            r.raise_for_status()
            return await r.json()

    async def step(self):
        if not self.store.ready:
            return
        got = await self.call("todo/get_items", {"entity_id": self.entity, "status": ["needs_action"]}, True)
        hub = {key(i["summary"]): (i["uid"], i["summary"].strip())
               for i in got["service_response"][self.entity]["items"] if i.get("summary", "").strip()}
        who = ""
        async with self.session.get(f"{self.base}/states/{SPEAKER}", headers=self.head) as r:
            if r.status == 200:
                who = (await r.json()).get("state", "")
        add, tick = merge(self.store, hub, set(hub) & self.seen, who)
        self.seen = set(hub)
        for name in add:
            await self.call("todo/add_item", {"entity_id": self.entity, "item": name})
        for uid in tick:
            await self.call("todo/update_item", {"entity_id": self.entity, "item": uid, "status": "completed"})



def make_app(store, ingress="172.30.32.2", auth=None, tunnel=None, public=False):
    """The page. Behind Home Assistant's ingress, or (public=True) behind its own login for the outside address."""
    @web.middleware
    async def guard(request, handler):
        if public:
            if request.path != "/login" and not auth.user(request.cookies.get(COOKIE)):
                if request.path == "/":
                    raise web.HTTPSeeOther("login")
                return web.Response(status=401)
        elif ingress and request.remote != ingress:
            return web.Response(status=403)
        resp = await handler(request)
        resp.headers["Cache-Control"] = "no-store"
        if public:
            resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                                 "Referrer-Policy": "no-referrer", "Strict-Transport-Security": "max-age=31536000"})
        return resp

    def ha_name(request):
        return (request.headers.get("X-Remote-User-Display-Name") or
                request.headers.get("X-Remote-User-Name") or "").strip()

    def login_page(message="", status=200):
        return web.Response(text=(HERE / "login.html").read_text().replace("{message}", message),
                            content_type="text/html", status=status)

    async def show_login(request):
        return login_page()

    async def do_login(request):
        if request.content_length is None or request.content_length > 4096:     # nobody unknown sends much
            raise web.HTTPRequestEntityTooLarge(max_size=4096, actual_size=request.content_length or 0)
        form = await request.post()
        address = request.headers.get("X-Forwarded-For", request.remote or "").split(",")[-1].strip()
        if auth.blocked(address):
            return login_page("Too many tries. Wait 15 minutes.", 429)
        token = auth.login(str(form.get("name", "")), str(form.get("password", "")), address)
        if not token:
            return login_page("That name and password do not match.", 401)
        resp = web.HTTPSeeOther("./")
        resp.set_cookie(COOKIE, token, max_age=SESSION_S, httponly=True, secure=True, samesite="Strict")
        return resp

    async def outside_state(request):
        state = tunnel.state if tunnel else {"status": "off", "link": "", "address": ""}
        return web.json_response({**state, "name": ha_name(request), "set": auth.has(ha_name(request))})

    async def set_password(request):
        try:
            auth.set_password(ha_name(request), str((await request.json())["password"]))
        except (ValueError, KeyError, TypeError) as e:
            raise web.HTTPBadRequest(text=str(e) if isinstance(e, ValueError) else "Not saved.")
        return web.json_response({"ok": True})

    async def index(request):
        if not store.ready:
            if public:
                raise web.HTTPNotFound()
            return web.FileResponse(HERE / "import.html")
        if (not public and tunnel and ha_name(request) and not auth.has(ha_name(request))
                and "open" not in request.query):
            return web.FileResponse(HERE / "outside.html")
        page = (store.site / "index.html").read_text().replace('src="/_blob/', 'src="_blob/')
        head = ('<!doctype html><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
                '<script src="shim.js"></script>')
        return web.Response(text=head + page, content_type="text/html")

    async def static(request):
        name = request.match_info["name"]
        if name == "shim.js":
            return web.FileResponse(HERE / "shim.js")
        if not NAME_RE.fullmatch(name) or not (store.site / name).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(store.site / name)

    async def read(request):
        rev = store.d["rev"]
        if request.query.get("rev") == str(rev):
            return web.json_response({"rev": rev})
        return web.json_response({"rev": rev, "db": store.d["db"]})

    async def write(request):
        try:
            b = await request.json()
            ident = store.write(b.get("op"), b.get("collection"), b.get("id"), copy.deepcopy(b.get("data")))
        except KeyError:
            raise web.HTTPNotFound()
        except (ValueError, TypeError, AttributeError):
            raise web.HTTPBadRequest()
        return web.json_response({"id": ident, "rev": store.d["rev"], "db": store.d["db"]})

    async def upload(request):
        body = await request.read()
        kind = request.content_type if re.fullmatch(r"image/(jpeg|png|webp|gif)", request.content_type) else None
        if not body or not kind:
            raise web.HTTPBadRequest()
        ident = secrets.token_hex(12)
        (store.folder / "assets" / ident).write_bytes(body)
        (store.folder / "assets" / f"{ident}.type").write_text(kind)
        return web.json_response({"id": ident})

    async def blob(request):
        path = store.folder / "assets" / request.match_info["id"]
        if not re.fullmatch(r"[0-9a-f]{24}", path.name) or not path.is_file():
            raise web.HTTPNotFound()
        kind = path.with_name(path.name + ".type").read_text()
        return web.Response(body=path.read_bytes(), content_type=kind)

    async def imported(request):
        if store.ready:
            raise web.HTTPConflict(text="Already imported.")
        try:
            store.import_bundle(await request.json())
        except (ValueError, KeyError, TypeError, AttributeError):
            raise web.HTTPBadRequest(text="That is not a Clubhouse file.")
        return web.json_response({"ok": True})

    app = web.Application(middlewares=[guard], client_max_size=16 * 1024 ** 2)
    app.add_routes([web.get("/", index), web.get("/api/db", read), web.post("/api/write", write),
                    web.post("/api/assets", upload), web.get("/_blob/{id}", blob)])
    if public:
        app.add_routes([web.get("/login", show_login), web.post("/login", do_login)])
    else:
        app.add_routes([web.post("/api/import", imported)])
        if auth:
            app.add_routes([web.get("/outside", lambda r: web.FileResponse(HERE / "outside.html")),
                            web.get("/api/outside", outside_state), web.post("/api/password", set_password)])
    app.add_routes([web.get("/{name}", static)])
    return app


async def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(), format="%(asctime)s %(message)s")
    store = Store(os.environ.get("DATA_DIR", "/data"))
    auth = Auth(store.folder)
    outside = os.environ.get("OUTSIDE") == "true"
    tunnel = Tunnel(str(store.folder), PUBLIC_PORT) if outside else None
    runner = web.AppRunner(make_app(store, auth=auth, tunnel=tunnel), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8099).start()
    if tunnel:
        public = web.AppRunner(make_app(store, auth=auth, public=True), access_log=None)
        await public.setup()
        await web.TCPSite(public, "127.0.0.1", PUBLIC_PORT).start()     # only the tunnel on this box reaches it
        # no address is opened before someone can log in
        waiting = asyncio.create_task(tunnel.run(lambda: store.ready and bool(auth.d["users"])))
    async with aiohttp.ClientSession() as session:
        hub = Hub(store, session, "http://supervisor/core/api", os.environ.get("SUPERVISOR_TOKEN", ""),
                  os.environ.get("LIST_ENTITY") or "todo.shopping_list")
        while True:
            try:
                await hub.step()
            except Exception as e:  # the hub restarting must not stop the app
                log.warning("Round failed: %s", type(e).__name__)
            await asyncio.sleep(POLL_S)


if __name__ == "__main__":
    asyncio.run(main())
