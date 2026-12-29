"""List link: what gets sent and when, with a made-up hub and task address. Run: python tests/test_shoplink.py"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from aiohttp import web
import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shoplink"))
import app       # noqa: E402

bad = 0


def check(name, got, want):
    global bad
    if got != want:
        bad += 1
        print("FAIL", name, "\n   got ", got, "\n   want", want)


async def main():
    items, fired, code, sensor, who = [{"uid": "old", "summary": "Old thing"}], [], [200], [], ["unknown"]

    async def get_items(req):
        return web.json_response({"service_response": {"todo.shopping_list": {"items": items}}})

    async def speaker(req):
        return web.json_response({"state": who[0]})

    async def set_state(req):
        sensor.append(await req.json())
        return web.json_response({})

    async def fire(req):
        fired.append((req.headers.get("Authorization"), req.headers.get("anthropic-beta"), await req.json()))
        return web.json_response({}, status=code[0])

    server = web.Application()
    server.add_routes([web.post("/services/todo/get_items", get_items), web.get("/states/" + app.SPEAKER, speaker),
                       web.post("/states/" + app.SENSOR, set_state), web.post("/fire", fire)])
    runner = web.AppRunner(server)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"
    app.HA = url
    now = [1000.0]
    state = Path(tempfile.mkdtemp()) / "state.json"

    def link(token="secret"):
        return app.Link("todo.shopping_list", url + "/fire", token, 45, state, lambda: now[0])

    def texts():
        return [json.loads(f[2]["text"]) for f in fired]

    async with aiohttp.ClientSession() as s:
        async def round_(x, later=0):
            now[0] += later
            await app.step(x, s, {})

        unset = app.Link("todo.shopping_list", "", "", 45, state, lambda: now[0])
        await round_(unset)
        check("unset sensor", sensor[-1]["state"], "not set up")
        items.append({"uid": "1", "summary": "Toilet paper"})
        await round_(unset, 100)
        check("nothing sent while unset", fired, [])

        a = link()                                   # token filled in, app restarted
        await round_(a)
        check("waiting item sent after setup, old one not", texts(), [{"items": ["Toilet paper"], "who": ""}])
        check("headers", fired[0][:2], ("Bearer secret", "experimental-cc-routine-2026-04-01"))
        await round_(a, 500)
        check("sent once", len(fired), 1)

        who[0] = "Sam"
        items.append({"uid": "2", "summary": "Sugar"})
        await round_(a, 15)
        check("waits for quiet", len(fired), 1)
        items.append({"uid": "3", "summary": "Olives"})
        await round_(a, 30)
        check("new item restarts the wait", len(fired), 1)
        await round_(a, 50)
        check("one call for both", texts()[-1], {"items": ["Sugar", "Olives"], "who": "Sam"})

        items.append({"uid": "4", "summary": "Milk"})
        await round_(a, 15)
        await round_(a, 50)
        check("keeps the gap between calls", len(fired), 2)
        code[0] = 401
        await round_(a, 200)
        check("refused", (sensor[-1]["state"], sensor[-1]["attributes"]["waiting"]), ("token refused", 1))
        await round_(a, 60)
        check("no hammering", len(fired), 3)
        code[0] = 200
        b = link()                                   # restart keeps what waits
        await round_(b, 300)
        check("sent after restart", texts()[-1]["items"], ["Milk"])

        items.append({"uid": "5", "summary": "Some x and y"})
        await round_(b, 200)
        items[-1:] = [{"uid": "6", "summary": "X"}, {"uid": "7", "summary": "Y"}]   # split on the hub
        await round_(b, 15)
        await round_(b, 50)
        check("split items, not the original", texts()[-1]["items"], ["X", "Y"])
    await runner.cleanup()
    print("all ok" if not bad else f"{bad} failed")
    sys.exit(1 if bad else 0)


asyncio.run(main())
