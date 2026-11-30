"""End-to-end test of Metrics against a fake Home Assistant and Supervisor.
Checks the timings, that no spoken words leave the hub, and that the app only reads.
Run: python tests/test_metrics.py"""
import asyncio, json, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "metrics")
import metrics as report
from aiohttp import web, ClientSession

SECRET_WORDS = ["oat milk", "Turn off the kitchen", "Done, kitchen lights off"]
T0 = datetime.now(timezone.utc) - timedelta(minutes=5)


def at(s):
    return (T0 + timedelta(seconds=s)).isoformat()


CLAUDE_RUN = [  # a question answered by Claude, streamed into the voice
    {"type": "run-start", "data": {"pipeline": "p1"}, "timestamp": at(0)},
    {"type": "wake_word-start", "data": {}, "timestamp": at(0)},
    {"type": "stt-start", "data": {}, "timestamp": at(0.1)},
    {"type": "stt-vad-end", "data": {"timestamp": 2000}, "timestamp": at(2.0)},
    {"type": "stt-end", "data": {"stt_output": {"text": "Put oat milk on the list"}}, "timestamp": at(2.3)},
    {"type": "intent-start", "data": {}, "timestamp": at(2.3)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"role": "assistant"}}, "timestamp": at(3.0)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"tool_calls": [{"tool_name": "HassListAddItem",
                                                                          "tool_args": {"item": "oat milk"}}]}},
     "timestamp": at(3.1)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"role": "tool_result"}}, "timestamp": at(3.2)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"role": "assistant"}}, "timestamp": at(3.3)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"content": "Added oat milk to the shopping list, "}},
     "timestamp": at(3.8)},
    {"type": "intent-progress", "data": {"chat_log_delta": {"content": "anything else you need from the shop today?"}},
     "timestamp": at(3.9)},
    {"type": "intent-progress", "data": {"tts_start_streaming": True}, "timestamp": at(3.9)},
    {"type": "intent-end", "data": {"processed_locally": False, "intent_output": {"response": {
        "response_type": "action_done", "speech": {"plain": {"speech": "Added oat milk ..."}}}}}, "timestamp": at(4.4)},
    {"type": "tts-start", "data": {"tts_input": "Added oat milk to the shopping list"}, "timestamp": at(4.4)},
    {"type": "tts-end", "data": {"tts_output": {"url": "/api/tts_proxy/x"}}, "timestamp": at(4.4)},
    {"type": "run-end", "data": None, "timestamp": at(8.0)},
]
LOCAL_RUN = [  # a light command handled on the hub
    {"type": "run-start", "data": {}, "timestamp": at(60)},
    {"type": "stt-start", "data": {}, "timestamp": at(60.1)},
    {"type": "stt-vad-end", "data": {}, "timestamp": at(61.5)},
    {"type": "stt-end", "data": {"stt_output": {"text": "Turn off the kitchen"}}, "timestamp": at(61.8)},
    {"type": "intent-start", "data": {}, "timestamp": at(61.8)},
    {"type": "intent-end", "data": {"processed_locally": True, "intent_output": {"response": {
        "response_type": "action_done", "speech": {"plain": {"speech": "Done, kitchen lights off"}}}}}, "timestamp": at(61.9)},
    {"type": "tts-start", "data": {"tts_input": "Done, kitchen lights off"}, "timestamp": at(61.9)},
    {"type": "tts-end", "data": {}, "timestamp": at(61.95)},
    {"type": "run-end", "timestamp": at(63)},
]
RUNNING = [{"type": "run-start", "data": {}, "timestamp": at(200)}]

calls = {"http": [], "ws": []}


async def states(req):
    calls["http"].append((req.method, req.path))
    return web.json_response([
        {"entity_id": "sensor.air_purifier_pm2_5", "state": "2", "attributes": {"friendly_name": "PM2.5", "unit_of_measurement": "µg/m³"}, "last_changed": at(0)},
        {"entity_id": "light.corridor", "state": "unavailable", "attributes": {"friendly_name": "Corridor"}, "last_changed": at(0)},
        {"entity_id": "update.vera_update", "state": "off", "attributes": {"installed_version": "1.2.0", "latest_version": "1.2.0"}, "last_changed": at(0)},
        {"entity_id": "person.someone", "state": "home", "attributes": {}, "last_changed": at(0)},
    ])


async def sup(req):
    calls["http"].append((req.method, req.path))
    if req.headers.get("Authorization") != "Bearer tok":
        return web.json_response({}, status=401)
    if req.path == "/core/stats":
        return web.json_response({"result": "error"}, status=403)
    data = {"/core/info": {"version": "2026.11.3", "version_latest": "2026.11.3"},
            "/os/info": {"version": "17.1", "version_latest": "17.1", "board": "generic-x86-64"},
            "/addons": {"addons": [{"name": "Vera", "slug": "2cc80adb_vera", "version": "1.2.0", "state": "started",
                                    "update_available": False}]}}[req.path]
    return web.json_response({"result": "ok", "data": data})


async def ws_handler(req):
    ws = web.WebSocketResponse()
    await ws.prepare(req)
    await ws.send_json({"type": "auth_required"})
    auth = await ws.receive_json()
    if auth.get("access_token") != "tok":
        await ws.send_json({"type": "auth_invalid"}); return ws
    await ws.send_json({"type": "auth_ok"})
    async for msg in ws:
        m = json.loads(msg.data)
        calls["ws"].append(m["type"])
        res = None
        if m["type"] == "assist_pipeline/pipeline/list":
            res = {"pipelines": [{"id": "p1", "name": "Allegra"}], "preferred_pipeline": "p1"}
        elif m["type"] == "assist_pipeline/pipeline_debug/list":
            res = {"pipeline_runs": [{"pipeline_run_id": r, "timestamp": at(0)} for r in ("r1", "r2", "r3")]}
        elif m["type"] == "assist_pipeline/pipeline_debug/get":
            res = {"events": {"r1": CLAUDE_RUN, "r2": LOCAL_RUN, "r3": RUNNING}[m["pipeline_run_id"]]}
        elif m["type"] == "system_log/list":
            res = [{"name": "custom_components.x", "message": ["Timeout talking to device"], "level": "ERROR",
                    "timestamp": T0.timestamp(), "count": 3},
                   {"name": "homeassistant.core", "message": ["just info"], "level": "INFO", "timestamp": T0.timestamp(), "count": 1}]
        if m["type"] == "config/device_registry/list":
            res = [{"id": "d1", "name": "Air purifier", "manufacturer": "Philips", "area_id": "living"}]
        elif m["type"] == "config/entity_registry/list":
            res = [{"entity_id": "sensor.air_purifier_pm2_5", "device_id": "d1"}]
        elif m["type"] == "config/area_registry/list":
            res = [{"area_id": "living", "name": "Living Room"}]
        await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": res})
    return ws


async def main():
    app = web.Application()
    app.router.add_get("/api/states", states)
    app.router.add_get("/api/websocket", ws_handler)
    for p in ("/core/info", "/os/info", "/addons", "/core/stats"):
        app.router.add_get(p, sup)
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18123); await site.start()

    checks = []
    def check(name, ok): checks.append((name, bool(ok))); print(("ok  " if ok else "FAIL"), name)

    with tempfile.TemporaryDirectory() as tmp:
        out, data = Path(tmp) / "share" / "metrics", Path(tmp) / "data"
        data.mkdir()
        async with ClientSession() as s:
            hub = report.Hub(s, "tok", "http://127.0.0.1:18123/api", "ws://127.0.0.1:18123/api/websocket",
                             "http://127.0.0.1:18123")
            rep = report.Reporter(hub, out, data, keep_days=30)
            r1 = await rep.cycle()
            r2 = await rep.cycle()   # second pass must not duplicate runs
            # refusing writes
            try:
                await hub.command("light/turn_off"); refused = False
            except PermissionError:
                refused = True
            await hub.close()

        text = (out / "report.json").read_text() + (out / "runs.jsonl").read_text()
        rep_json = json.loads((out / "report.json").read_text())
        runs = [json.loads(l) for l in (out / "runs.jsonl").read_text().splitlines()]
        claude = next(r for r in runs if r["run_id"] == "r1")
        local = next(r for r in runs if r["run_id"] == "r2")

        check("two finished runs recorded, the running one skipped", len(runs) == 2)
        check("no duplicates on the second pass", len(runs) == 2 and r2["last_24h"]["requests"] == 2)
        check("Claude run: speech-to-text 0.3 s", claude["speech_to_text"] == 0.3)
        check("Claude run: first words after 1.5 s of thinking", claude["thinking_to_first_words"] == 1.5)
        check("Claude run: voice starts 1.9 s after you stop (streamed)", claude["wait_after_you_stop"] == 1.9 and claude["voice_streamed"])
        check("Claude run: tool name kept, arguments not", claude["tools"] == ["HassListAddItem"])
        check("Claude run: handled by claude", claude["handled"] == "claude")
        check("Local run: handled locally, wait 0.45 s", local["handled"] == "locally" and local["wait_after_you_stop"] == 0.45)
        check("no spoken words anywhere in the output", not any(w.lower() in text.lower() for w in SECRET_WORDS))
        check("24h figures in plain words", rep_json["last_24h"]["in_words"][0].startswith("2 requests"))
        check("errors: only warnings and above", [e["level"] for e in rep_json["errors"]] == ["ERROR"])
        check("devices: unavailable listed, people left out",
              rep_json["devices"]["unavailable"] == ["light.corridor"] and all(e["entity"] != "person.someone" for e in rep_json["devices"]["entities"]))
        check("system: versions read; no requests the low role can't make",
              rep_json["system"]["core"]["version"] == "2026.11.3" and "apps" not in rep_json["system"]
              and ("GET", "/addons") not in calls["http"] and ("GET", "/core/stats") not in calls["http"])
        check("only GET requests were made", all(m == "GET" for m, _ in calls["http"]))
        check("only read commands were sent", set(calls["ws"]) <= report.READ_COMMANDS)
        check("a write command is refused before sending", refused and "light/turn_off" not in calls["ws"])
        check("a copy is kept in the app's own folder", (data / "report.json").exists())
        check("hub hardware read from the real counters", isinstance(rep_json["hub_hardware"].get("memory_used_pct"), float))
        check("hardware CSV written to the shared folder", any(out.glob("hardware-*.csv")))
        check("devices grouped", rep_json["by_device"][0]["device"] == "Air purifier" and rep_json["by_device"][0]["area"] == "Living Room")
        check("hub in plain words", rep_json["hub_in_words"].startswith("Hub: "))

    # shared folder missing: still writes locally, no crash
    with tempfile.TemporaryDirectory() as tmp:
        blocker = Path(tmp) / "share"; blocker.write_text("not a folder")
        data = Path(tmp) / "data"; data.mkdir()
        async with ClientSession() as s:
            hub = report.Hub(s, "tok", "http://127.0.0.1:18123/api", "ws://127.0.0.1:18123/api/websocket", "http://127.0.0.1:18123")
            rep = report.Reporter(hub, blocker / "metrics", data, keep_days=30)
            await rep.cycle(); await hub.close()
        check("Mac off: report kept in the app's folder", (data / "report.json").exists())

    await runner.cleanup()
    bad = sum(not ok for _, ok in checks)
    print(f"\n{len(checks) - bad}/{len(checks)} passed")
    sys.exit(1 if bad else 0)

asyncio.run(main())
