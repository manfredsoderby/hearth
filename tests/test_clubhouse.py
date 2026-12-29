"""Clubhouse: import, storage calls, one shopping list both ways, restarts. Run: python tests/test_clubhouse.py"""
import asyncio
import base64
import sys
import tempfile
from pathlib import Path

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "clubhouse"))
import app       # noqa: E402
import tunnel    # noqa: E402

bad = 0


def check(name, got, want):
    global bad
    if got != want:
        bad += 1
        print("FAIL", name, "\n   got ", got, "\n   want", want)


async def serve(application):
    runner = web.AppRunner(application)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}"


async def outside_checks(store):
    """The outside listener: nothing without a login, no import or password pages, wrong guesses slowed down."""
    auth = app.Auth(store.folder)
    inner_server, inner = await serve(app.make_app(store, ingress="127.0.0.1", auth=auth, tunnel=tunnel.Tunnel("x", 1)))
    server, url = await serve(app.make_app(store, auth=auth, public=True))
    async with aiohttp.ClientSession() as s:
        me = {"X-Remote-User-Display-Name": "Alex"}
        check("asked for a password first", "Choose a password" in await (await s.get(inner + "/", headers=me)).text(),
              True)
        check("page still opens", "shim.js" in await (await s.get(inner + "/?open", headers=me)).text(), True)
        short = await s.post(inner + "/api/password", json={"password": "short"}, headers=me)
        check("short refused", short.status, 400)
        check("saved", (await s.post(inner + "/api/password", json={"password": "correct horse 9"},
                                     headers=me)).status, 200)
        check("no plain password on disk", "correct horse" in (store.folder / "auth.json").read_text(), False)
        r = await s.get(url + "/", allow_redirects=False)
        check("sent to login", (r.status, r.headers["Location"]), (303, "login"))
        for path in ("/api/db", "/receipt.js", "/shim.js", "/_blob/" + "0" * 24, "/api/outside", "/outside"):
            check("closed " + path, (await s.get(url + path)).status, 401)
        check("no write", (await s.post(url + "/api/write", json={})).status, 401)
        r = await s.post(url + "/login", data={"name": "alex", "password": "nope"})
        check("wrong password", r.status, 401)
        r = await s.post(url + "/login", data={"name": "ALEX", "password": "correct horse 9"}, allow_redirects=False)
        cookie = r.cookies["clubhouse"]
        check("cookie locked down", (r.status, cookie["httponly"], cookie["secure"], cookie["samesite"]),
              (303, True, True, "Strict"))
        head = {"Cookie": "clubhouse=" + cookie.value}
        check("in", "items" in (await (await s.get(url + "/api/db", headers=head)).json())["db"], True)
        check("no import outside", (await s.post(url + "/api/import", json={}, headers=head)).status in (404, 405),
              True)
        check("no password change outside", (await s.post(url + "/api/password", json={}, headers=head)).status
              in (404, 405), True)
        r = await s.post(url + "/login", data={"name": "alex", "password": "x" * 5000})
        check("big sign-in refused", r.status, 413)
        for _ in range(8):
            await s.post(url + "/login", data={"name": "alex", "password": "nope"})
        r = await s.post(url + "/login", data={"name": "alex", "password": "correct horse 9"})
        check("guessing is stopped", r.status, 429)
        check("session survives restart", app.Auth(store.folder).user(cookie.value), "alex")
    for x in (inner_server, server):
        await x.cleanup()


async def main():
    todo, n = [], [0]

    def add(name):
        n[0] += 1
        todo.append({"uid": str(n[0]), "summary": name, "status": "needs_action"})

    async def get_items(req):
        return web.json_response({"service_response": {"todo.shopping_list": {
            "items": [i for i in todo if i["status"] == "needs_action"]}}})

    async def add_item(req):
        add((await req.json())["item"])
        return web.json_response([])

    async def update_item(req):
        b = await req.json()
        next(i for i in todo if i["uid"] == b["item"])["status"] = b["status"]
        return web.json_response([])

    async def speaker(req):
        return web.json_response({"state": "Sam"})

    fake = web.Application()
    fake.add_routes([web.post("/services/todo/get_items", get_items), web.post("/services/todo/add_item", add_item),
                     web.post("/services/todo/update_item", update_item),
                     web.get("/states/" + app.SPEAKER, speaker)])
    hub_server, hub_url = await serve(fake)
    store = app.Store(tempfile.mkdtemp())
    server, url = await serve(app.make_app(store, ingress="127.0.0.1"))
    closed, closed_url = await serve(app.make_app(store))

    bundle = {"files": {"index.html": base64.b64encode(b'<p>page</p><img src="/_blob/x">').decode()},
              "db": {"items": {app.item_id("Olives"): {"name": "Olives", "done": False, "prio": "out"}},
                     "config": {"people": {"a": "Alex", "b": "Sam"}}}}

    async with aiohttp.ClientSession() as s:
        hub = app.Hub(store, s, hub_url, "t", "todo.shopping_list")

        async def step():
            await hub.step()

        def names(done=False):
            return sorted(v["name"] for v in store.col("items").values() if v.get("done", False) == done)

        def on_hub():
            return sorted(i["summary"] for i in todo if i["status"] == "needs_action")

        check("only Home Assistant may connect", (await s.get(closed_url + "/")).status, 403)
        check("asks for the file", "clubhouse-import" in await (await s.get(url + "/")).text(), True)
        add("Sugar")
        await step()
        check("nothing synced before import", store.d["synced"], [])
        check("bad file", (await s.post(url + "/api/import", json={"files": {"../x": ""}, "db": {}})).status, 400)
        check("import", (await s.post(url + "/api/import", json=bundle)).status, 200)
        check("import once", (await s.post(url + "/api/import", json=bundle)).status, 409)
        page = await (await s.get(url + "/")).text()
        check("shim first, photo address relative", (page.index("shim.js") < page.index("<p>"), 'src="_blob/x"' in page),
              (True, True))

        await step()
        await step()
        check("first meeting joins both", (names(), on_hub()), (["Olives", "Sugar"], ["Olives", "Sugar"]))
        check("speaker is the adder", store.col("items")[app.item_id("Sugar")]["addedBy"], "b")
        async def w(**body):
            return await (await s.post(url + "/api/write", json=body)).json()

        await w(op="update", collection="items", id=app.item_id("Sugar"), data={"done": True})
        await step()
        check("bought on the page is ticked on the hub", on_hub(), ["Olives"])
        todo[1 if todo[1]["summary"] == "Olives" else 0]["status"] = "completed"
        for i in todo:
            i["status"] = "completed"
        await step()
        check("ticked on the hub is done on the page", names(), [])
        add("Sugar")
        await step()
        check("waits one round, for splitting", names(), [])
        await step()
        check("comes back with its count", (names(), store.col("items")[app.item_id("Sugar")]["timesAdded"]),
              (["Sugar"], 2))

        r = await w(op="add", collection="ledger", data={"amountOre": 100})
        check("add gives an id", r["db"]["ledger"][r["id"]], {"amountOre": 100})
        check("same revision, no data", "db" in await (await s.get(f"{url}/api/db?rev={r['rev']}")).json(), False)
        check("update of nothing", (await s.post(url + "/api/write", json={
            "op": "update", "collection": "ledger", "id": "no", "data": {}})).status, 404)
        up = await (await s.post(url + "/api/assets", data=b"abc", headers={"Content-Type": "image/png"})).json()
        check("photo back", await (await s.get(f"{url}/_blob/{up['id']}")).read(), b"abc")
        check("kept after restart", app.Store(store.folder).col("ledger")[r["id"]], {"amountOre": 100})
    await outside_checks(store)
    for x in (hub_server, server, closed):
        await x.cleanup()
    check("page id", app.item_id("Cat food"), "cat-food-1yt88ko")
    print("all ok" if not bad else f"{bad} failed")
    sys.exit(1 if bad else 0)


asyncio.run(main())
