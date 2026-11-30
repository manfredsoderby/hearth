"""Metrics keeps working when Home Assistant drops the websocket between or during reads.
Run: python tests/test_metrics_reconnect.py"""
import asyncio, json, sys, tempfile, logging
from pathlib import Path
sys.path.insert(0, "metrics"); sys.path.insert(0, "tests")
import metrics as report
from aiohttp import web, ClientSession, WSMsgType

RUN = [{"type": "run-start", "timestamp": "2026-11-30T01:00:00+00:00"},
       {"type": "stt-vad-end", "timestamp": "2026-11-30T01:00:02+00:00"},
       {"type": "stt-end", "timestamp": "2026-11-30T01:00:02.3+00:00"},
       {"type": "intent-start", "timestamp": "2026-11-30T01:00:02.3+00:00"},
       {"type": "intent-end", "data": {"processed_locally": True}, "timestamp": "2026-11-30T01:00:02.4+00:00"},
       {"type": "tts-end", "timestamp": "2026-11-30T01:00:02.45+00:00"},
       {"type": "run-end", "timestamp": "2026-11-30T01:00:03+00:00"}]
connections = 0

async def ws_handler(req):
    global connections
    connections += 1
    n = connections
    ws = web.WebSocketResponse(); await ws.prepare(req)
    await ws.send_json({"type": "auth_required"}); await ws.receive_json(); await ws.send_json({"type": "auth_ok"})
    answered = 0
    async for msg in ws:
        m = json.loads(msg.data)
        if n == 1 and answered == 1:      # the first connection dies after one answer
            await ws.close(); break
        res = {"assist_pipeline/pipeline/list": {"pipelines": [{"id": "p1", "name": "Allegra"}]},
               "assist_pipeline/pipeline_debug/list": {"pipeline_runs": [{"pipeline_run_id": "r1"}]},
               "assist_pipeline/pipeline_debug/get": {"events": RUN},
               "system_log/list": []}[m["type"]]
        await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": res}); answered += 1
    return ws

async def ok(req): return web.json_response([] if req.path == "/api/states" else {"data": {}})

async def main():
    app = web.Application(); app.router.add_get("/api/websocket", ws_handler)
    for p in ("/api/states", "/core/info", "/os/info", "/addons", "/core/stats"): app.router.add_get(p, ok)
    r = web.AppRunner(app); await r.setup(); await web.TCPSite(r, "127.0.0.1", 18124).start()
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        share = Path(tmp) / "share"; (share / "notmounted").mkdir(parents=True); data = Path(tmp) / "data"; data.mkdir()
        async with ClientSession() as s:
            hub = report.Hub(s, "tok", "http://127.0.0.1:18124/api", "ws://127.0.0.1:18124/api/websocket", "http://127.0.0.1:18124")
            rep = report.Reporter(hub, share / "notmounted" / "metrics", data, 30)
            records = []
            h = logging.Handler(); h.emit = lambda rec: records.append(rec.getMessage()); logging.getLogger("metrics").addHandler(h)
            rep.check_folder(share)
            await rep.cycle()          # connection drops mid-read
            await rep.cycle()          # must reconnect and record the run
            await rep.cycle()
        runs = [json.loads(l) for l in (data / "runs.jsonl").read_text().splitlines() if l.strip()]
        results.append(("run recorded after the connection dropped", len(runs) == 1))
        results.append(("a new connection was opened", connections >= 2))
        results.append(("warns when the folder isn't a mounted network folder", any("not a mounted network folder" in m for m in records)))
    await r.cleanup()
    for name, good in results: print(("ok  " if good else "FAIL"), name)
    bad = sum(not g for _, g in results); print(f"\n{len(results) - bad}/{len(results)} passed"); sys.exit(1 if bad else 0)

asyncio.run(main())
