"""Breaker tests: counting, and a full trip/restore against a fake Home Assistant. Run: python tests/test_breaker.py"""
import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "breaker"))
import breaker as b  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


# --- money jars and cost ----------------------------------------------------
j = b.Jar(size=0.05, refill_per_hour=0.20, now=0)
check("a full jar takes normal calls", not any(j.spend(0.0001, i * 4) for i in range(100)))
j = b.Jar(size=0.05, refill_per_hour=0.20, now=0)
tripped_at = next(i for i in range(10**6) if j.spend(0.0001, i * 0.6))
minutes = tripped_at * 0.6 / 60
check(f"a loop (a call every 0.6 s) runs dry in ~7 min (got {minutes:.1f})", 5 < minutes < 10)
j = b.Jar(size=0.05, refill_per_hour=0.20, now=0)
check("heaviest human use (15 calls/min) for 3 hours never runs dry",
      not any(j.spend(0.0001, i * 4) for i in range(2700)))
j = b.Jar(size=0.01, refill_per_hour=0.01, now=0)
n = next(i for i in range(10**6) if j.spend(0.0001, i * 0.6))
check(f"nobody-started jar: a loop trips it in ~100 calls, about a minute (got {n + 1} calls, {(n + 1) * 0.6:.0f} s)",
      80 <= n + 1 <= 110)
pr = b.Prices()
cold = pr.call_cost(81 * 4, 60 * 4, 0)
warm = pr.call_cost(150 * 4, 50 * 4, 10)
check(f"cold call ~$0.0008 (got {cold:.5f})", 0.0007 < cold < 0.0009)
check(f"warm call ~$0.0001 (got {warm:.5f})", 0.00008 < warm < 0.00012)
check("cache goes cold after 5 minutes", pr.call_cost(0, 4, 10 + 301) > 0.0007)
check("text size counts tool calls and results",
      b.text_size({"content": "abcd", "tool_calls": [{"tool_name": "x"}]}) > 4)

pipe = {"id": "p1", "name": "Allegra", "conversation_engine": "conversation.claude", "conversation_language": "*",
        "language": "en", "stt_engine": "stt.whisper", "stt_language": "en", "tts_engine": "tts.vera",
        "tts_language": "en", "tts_voice": None, "wake_word_entity": None, "wake_word_id": None,
        "prefer_local_intents": True}
lv = b.local_version(pipe)
check("local version uses HA's agent in the pipeline language",
      lv["conversation_engine"] == b.LOCAL_AGENT and lv["conversation_language"] == "en"
      and lv["tts_engine"] == "tts.vera" and "id" not in lv)


# --- fake Home Assistant ---------------------------------------------------
class FakeHA:
    def __init__(self):
        self.pipeline = dict(pipe)
        self.entry_disabled = None
        self.notifications = []
        self.index_sub = None
        self.conv_subs = {}
        self.ws = None
        self.logs = {}

    async def handle(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        await ws.send_json({"type": "auth_required"})
        await ws.receive_json()
        await ws.send_json({"type": "auth_ok"})
        async for msg in ws:
            m = json.loads(msg.data)
            t, mid = m["type"], m["id"]
            result, ok = None, True
            if t == "config_entries/get":
                result = [{"entry_id": "E1", "domain": "anthropic"}]
            elif t == "config/entity_registry/list":
                result = [{"entity_id": "conversation.claude", "platform": "anthropic"},
                          {"entity_id": "light.kitchen", "platform": "wiz"}]
            elif t == "conversation/chat_log/subscribe_index":
                self.index_sub = mid
            elif t == "conversation/chat_log/subscribe":
                self.conv_subs[m["conversation_id"]] = mid
            elif t == "assist_pipeline/pipeline_debug/list":
                result = {"pipeline_runs": [{"pipeline_run_id": "r1"}]}
            elif t == "assist_pipeline/pipeline_debug/get":
                result = {"events": [{"type": "intent-start", "data": {"conversation_id": "voice"}}]}
            elif t == "assist_pipeline/pipeline/list":
                result = {"pipelines": [self.pipeline], "preferred_pipeline": "p1"}
            elif t == "assist_pipeline/pipeline/update":
                fields = {k: v for k, v in m.items() if k not in ("id", "type", "pipeline_id")}
                missing = [k for k in ("conversation_engine", "conversation_language", "language", "name") if k not in fields]
                ok = not missing
                self.pipeline = {"id": "p1", **fields}
            elif t == "config_entries/disable":
                self.entry_disabled = m["disabled_by"]
            elif t == "get_states":
                result = [{"entity_id": "conversation.claude", "state": "unavailable" if self.entry_disabled else "unknown"}]
            elif t == "call_service":
                self.notifications.append(m["service_data"])
            await ws.send_json({"id": mid, "type": "result", "success": ok, "result": result,
                                **({} if ok else {"error": {"message": "bad"}})})
            if t == "conversation/chat_log/subscribe_index":
                await ws.send_json({"id": mid, "type": "event",
                                    "event": {"event_type": "initial_state", "data": []}})
            if t == "conversation/chat_log/subscribe":
                cid = m["conversation_id"]
                await ws.send_json({"id": mid, "type": "event", "event": {
                    "event_type": "initial_state", "data": {"conversation_id": cid, "content": self.logs.get(cid, [])}}})
        return ws

    async def new_conversation(self, cid, replies):
        """A conversation appears, then Claude adds replies to it."""
        stamp = datetime.now(timezone.utc)
        self.logs[cid] = []
        await self.ws.send_json({"id": self.index_sub, "type": "event",
                                 "event": {"event_type": "created", "conversation_id": cid, "data": {}}})
        await asyncio.sleep(0.05)
        for i in range(replies):
            content = {"role": "assistant", "agent_id": "conversation.claude", "content": "zebra-words",
                       "created": (stamp + timedelta(milliseconds=i)).isoformat()}
            self.logs[cid].append(content)
            if cid in self.conv_subs:
                await self.ws.send_json({"id": self.conv_subs[cid], "type": "event",
                                         "event": {"event_type": "content_added", "data": {"content": content}}})
        await asyncio.sleep(0.1)


async def scenario():
    fake = FakeHA()
    app = web.Application()
    app.router.add_get("/ws", fake.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    data = Path(tempfile.mkdtemp())

    async with aiohttp.ClientSession() as session:
        hub = b.Hub(session, "t", f"ws://127.0.0.1:{port}/ws")
        brk = b.Breaker(hub, data, started=(0.05, 0.20), unstarted=(0.01, 0.01))
        task = asyncio.create_task(brk.session())
        await asyncio.sleep(0.2)
        await fake.new_conversation("voice", 30)
        check("30 calls one of you started do not trip", fake.pipeline["conversation_engine"] == "conversation.claude"
              and fake.entry_disabled is None)
        await fake.new_conversation("automation", 200)
        await asyncio.sleep(0.3)
        check("200 quick calls nobody started switch the pipeline to the local agent",
              fake.pipeline["conversation_engine"] == b.LOCAL_AGENT and fake.pipeline["conversation_language"] == "en")
        check("pipeline keeps its voice and wake settings", fake.pipeline["tts_engine"] == "tts.vera"
              and fake.pipeline["prefer_local_intents"] is True)
        check("runaway disables the Anthropic integration", fake.entry_disabled == "user")
        check("a notification is sent", len(fake.notifications) == 1)
        saved = json.loads((data / "state.json").read_text())
        check("state saved for the restore", saved["pipelines"]["p1"]["conversation_engine"] == "conversation.claude")
        check("no words stored", "zebra" not in json.dumps(saved))
        task.cancel()
        await hub.close()

        # app restart: restores everything
        hub2 = b.Hub(session, "t", f"ws://127.0.0.1:{port}/ws")
        brk2 = b.Breaker(hub2, data)
        task2 = asyncio.create_task(brk2.session())
        await asyncio.sleep(0.5)
        check("restart re-enables the integration", fake.entry_disabled is None)
        check("restart points the pipeline back at Claude", fake.pipeline["conversation_engine"] == "conversation.claude"
              and fake.pipeline["conversation_language"] == "*")
        check("state cleared after restore", json.loads((data / "state.json").read_text()) == {})
        task2.cancel()
        await hub2.close()
    await runner.cleanup()


asyncio.run(scenario())
print(f"\n{'all breaker tests pass' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
