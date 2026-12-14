"""Breaker: stops all Claude calls on the hub when they run away; local voice commands keep working.

Watches every reply Claude adds to Home Assistant's chat logs (voice, typed Assist, automations, AI tasks).
Each reply is one paid call to Claude. Its cost is estimated from the model's prices and the token counts
(the cached prompt plus the new text in and out). Costs come out of two money jars that refill over time:
  - calls a person started (a voice or typed Assist run): holds $0.05, refills $0.20 an hour
    (twice the heaviest possible human use, measured at $0.09 an hour);
  - calls nobody started (automations, loops): holds $0.01 (about 90 calls), refills $0.01 an hour.
A jar running dry trips the breaker:
  1. every Assist pipeline that uses Claude is switched to Home Assistant's own local agent
     (lights, timers and other known commands keep working; open questions get the local "sorry"),
  2. the Anthropic integration is disabled (nothing else can call Claude),
  3. a notification says what happened.
Restarting the app (or the hub) puts everything back as it was, then it keeps watching.
No words are kept: text lengths are counted in memory and dropped.
"""
import asyncio
import json
import logging
import os
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

log = logging.getLogger("breaker")

LOCAL_AGENT = "conversation.home_assistant"
PIPELINE_FIELDS = ("conversation_engine", "conversation_language", "language", "name", "stt_engine",
                   "stt_language", "tts_engine", "tts_language", "tts_voice", "wake_word_entity",
                   "wake_word_id", "prefer_local_intents", "acknowledge_media_id")


class Jar:
    """A money budget that refills at a steady rate. Spending past empty trips the breaker."""

    def __init__(self, size: float, refill_per_hour: float, now: float):
        self.size, self.rate = size, refill_per_hour / 3600
        self.level, self.at = size, now

    def spend(self, cost: float, now: float) -> bool:
        """Take one call's cost out. Returns True when the jar has run dry."""
        self.level = min(self.size, self.level + (now - self.at) * self.rate)
        self.at = now
        self.level -= cost
        return self.level < 0


class Prices:
    """USD per million tokens (Haiku 5.5, checked 30 Nov 2026) and the cached prompt size (measured)."""

    def __init__(self, prompt_tokens=6251, inp=0.10, out=0.50, cache_read=0.01, cache_write=0.125,
                 cache_minutes=5):
        self.prompt, self.inp, self.out = prompt_tokens, inp, out
        self.read, self.write, self.cache_s = cache_read, cache_write, cache_minutes * 60
        self.last_call = None

    def call_cost(self, new_chars: int, out_chars: int, now: float) -> float:
        """One call: the prompt (read from cache, or written if it went cold), new text in, text out.
        About 4 characters per token."""
        cold = self.last_call is None or now - self.last_call > self.cache_s
        self.last_call = now
        prompt_rate = self.write if cold else self.read
        return (self.prompt * prompt_rate + new_chars / 4 * self.inp + max(out_chars / 4, 1) * self.out) / 1e6


SEARCH_FEE = 0.01   # USD per web search, on top of the tokens
BUDGET_SENSOR = "sensor.hearth_breaker_budget"   # what is left for calls nobody started


def text_size(content: dict) -> int:
    """Characters in one chat-log entry (text, tool calls, tool results). Only the length is used."""
    size = 0
    for key in ("content", "thinking_content", "tool_calls", "tool_result", "result"):
        value = content.get(key)
        if value:
            size += len(value) if isinstance(value, str) else len(json.dumps(value, default=str))
    return size


def parse_ts(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def pipeline_fields(p: dict) -> dict:
    return {k: p[k] for k in PIPELINE_FIELDS if k in p}


def local_version(p: dict) -> dict:
    """The same pipeline with Home Assistant's local agent instead of Claude."""
    f = pipeline_fields(p)
    f["conversation_engine"] = LOCAL_AGENT
    f["conversation_language"] = p.get("language") or "en"
    return f


class Hub:
    """One websocket to Home Assistant: commands and subscriptions."""

    def __init__(self, session, token, ws_url):
        self.session, self.token, self.ws_url = session, token, ws_url
        self.ws = None
        self.msg_id = 0
        self.pending = {}
        self.handlers = {}
        self.reader = None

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
                        # a task, so a handler that sends a command can't block the reader that receives its result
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

    async def command(self, ctype, handler=None, **fields):
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        if handler:
            self.handlers[mid] = handler
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, 30)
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


class Breaker:
    def __init__(self, hub: Hub, data_dir: Path, started=(0.05, 0.20), unstarted=(0.01, 0.01),
                 prices: "Prices | None" = None, now: float | None = None):
        self.hub, self.state_file = hub, data_dir / "state.json"
        now = time.time() if now is None else now
        self.jars = {True: Jar(*started, now), False: Jar(*unstarted, now)}
        self.prices = prices or Prices()
        self.seen: set = set()
        self.pending: dict = {}
        self.started_by: dict = {}
        self.spent: dict = {True: 0.0, False: 0.0}
        self.claude_ids: set = set()
        self.entry_ids: list = []
        self.watched: set = set()
        self.tripping = False
        self.started = False

    # -- state ------------------------------------------------------------
    def load(self) -> dict:
        try:
            return json.loads(self.state_file.read_text())
        except (OSError, ValueError):
            return {}

    def save(self, state: dict):
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(self.state_file)

    # -- discovery --------------------------------------------------------
    async def find_claude(self):
        entries = await self.hub.command("config_entries/get", domain="anthropic")
        self.entry_ids = [e["entry_id"] for e in entries or []]
        reg = await self.hub.command("config/entity_registry/list")
        self.claude_ids = {e["entity_id"] for e in reg or [] if e.get("platform") == "anthropic"}
        self.claude_ids |= set(self.entry_ids)   # older pipelines name the agent by its entry id
        log.info("Watching %d Claude agent(s) from %d Anthropic entry(ies)",
                 len([i for i in self.claude_ids if "." in i]), len(self.entry_ids))

    # -- trip and restore -------------------------------------------------
    async def trip(self, person: bool):
        who = "calls one of you started" if person else "calls nobody started"
        jar = self.jars[person]
        log.warning("TRIPPED: the budget for %s ran dry (holds $%.2f, refills $%.2f an hour); "
                    "estimated spend since start: $%.4f", who, jar.size, jar.rate * 3600, self.spent[person])
        state = {"tripped_at": datetime.now(timezone.utc).isoformat(), "pipelines": {}, "entries": []}
        listing = await self.hub.command("assist_pipeline/pipeline/list")
        for p in listing.get("pipelines", []):
            if p.get("conversation_engine") in self.claude_ids:
                state["pipelines"][p["id"]] = pipeline_fields(p)
                self.save(state)   # saved before each change, so a crash can still be undone
                await self.hub.command("assist_pipeline/pipeline/update", pipeline_id=p["id"], **local_version(p))
                log.warning("Pipeline %s now uses the local agent", p.get("name"))
        for entry_id in self.entry_ids:
            state["entries"].append(entry_id)
            self.save(state)
            await self.hub.command("config_entries/disable", entry_id=entry_id, disabled_by="user")
            log.warning("Anthropic integration disabled")
        await self.notify(
            "Allegra: Claude switched off",
            f"Claude's spending on {who} ran past its budget (holds ${jar.size:.2f}, refills ${jar.rate * 3600:.2f} an hour). "
            "Claude is off; lights, timers and other known commands still work. "
            "Restart the Breaker app to switch Claude back on.")

    async def restore(self, state: dict):
        log.warning("Restoring after the trip at %s", state.get("tripped_at"))
        for entry_id in state.get("entries", []):
            try:
                await self.hub.command("config_entries/disable", entry_id=entry_id, disabled_by=None)
            except RuntimeError as e:
                log.warning("Could not re-enable %s: %s", entry_id, e)
        if state.get("pipelines"):
            await self.wait_for_agents(set(f["conversation_engine"] for f in state["pipelines"].values()))
        for pid, fields in state.get("pipelines", {}).items():
            try:
                await self.hub.command("assist_pipeline/pipeline/update", pipeline_id=pid, **fields)
                log.warning("Pipeline %s uses Claude again", fields.get("name"))
            except RuntimeError as e:
                log.warning("Could not restore pipeline %s: %s", fields.get("name"), e)
        self.save({})

    async def wait_for_agents(self, agent_ids: set, timeout: float = 90):
        """Wait until the Claude agents are loaded again before pointing pipelines back at them."""
        wanted = {a for a in agent_ids if a.startswith("conversation.")}
        end = time.monotonic() + timeout
        while wanted and time.monotonic() < end:
            states = await self.hub.command("get_states")
            ready = {s["entity_id"] for s in states if s["entity_id"] in wanted and s.get("state") != "unavailable"}
            if ready == wanted:
                return
            await asyncio.sleep(3)

    async def notify(self, title: str, message: str):
        try:
            await self.hub.command("call_service", domain="persistent_notification", service="create",
                                   service_data={"title": title, "message": message,
                                                 "notification_id": "hearth_breaker"})
        except RuntimeError as e:
            log.warning("Notification failed: %s", e)

    # -- watching ---------------------------------------------------------
    async def on_index(self, event: dict):
        etype = event.get("event_type")
        if etype == "initial_state":
            for log_ in event.get("data") or []:
                await self.watch(log_.get("conversation_id"), log_.get("content"))
        elif etype == "created":
            await self.watch(event.get("conversation_id"), None)
        elif etype == "deleted":
            self.watched.discard(event.get("conversation_id"))

    async def watch(self, conversation_id, contents):
        if not conversation_id or conversation_id in self.watched:
            return
        self.watched.add(conversation_id)
        await self.count(conversation_id, contents)

        async def handler(event, cid=conversation_id):
            etype, data = event.get("event_type"), event.get("data") or {}
            if etype == "initial_state":
                await self.count(cid, data.get("content"))
            elif etype == "content_added":
                await self.count(cid, [data.get("content")])
            elif etype == "deleted":
                self.watched.discard(cid)

        try:
            await self.hub.command("conversation/chat_log/subscribe", handler=handler,
                                   conversation_id=conversation_id)
        except RuntimeError:
            self.watched.discard(conversation_id)   # already gone

    async def person_started(self, conversation_id) -> bool:
        """True when a voice or typed Assist run (a person) started this conversation."""
        if conversation_id in self.started_by:
            return self.started_by[conversation_id]
        found = False
        try:
            listing = await self.hub.command("assist_pipeline/pipeline/list")
            for p in listing.get("pipelines", []):
                runs = await self.hub.command("assist_pipeline/pipeline_debug/list", pipeline_id=p["id"])
                for run in reversed(runs.get("pipeline_runs", [])):
                    d = await self.hub.command("assist_pipeline/pipeline_debug/get", pipeline_id=p["id"],
                                               pipeline_run_id=run["pipeline_run_id"])
                    if any(e.get("type") == "intent-start"
                           and (e.get("data") or {}).get("conversation_id") == conversation_id
                           for e in d.get("events", [])):
                        found = True
                        break
                if found:
                    break
        except RuntimeError as e:
            log.warning("Could not check who started a conversation (%s); counting it as started by a person", e)
            found = True
        self.started_by[conversation_id] = found
        if len(self.started_by) > 500:
            self.started_by.pop(next(iter(self.started_by)))
        return found

    async def count(self, conversation_id, contents):
        now = time.time()
        for c in contents or []:
            if not isinstance(c, dict):
                continue
            key = (conversation_id, str(c.get("created")), c.get("role"))
            if key in self.seen:
                continue
            self.seen.add(key)
            if len(self.seen) > 20000:
                self.seen = set(list(self.seen)[-5000:])
            if c.get("role") == "assistant" and c.get("agent_id") in self.claude_ids:
                ts = parse_ts(c.get("created")) or now
                if ts < now - 3600:
                    continue   # old history in a chat log: already paid for before we watched
                cost = self.prices.call_cost(self.pending.pop(conversation_id, 0), text_size(c), now)
                cost += SEARCH_FEE * sum(1 for t in c.get("tool_calls") or []
                                         if isinstance(t, dict) and t.get("tool_name") == "web_search")
                person = await self.person_started(conversation_id)
                self.spent[person] += cost
                if self.jars[person].spend(cost, now) and not self.tripping:
                    self.tripping = True   # set before the task starts, so only one trip runs
                    asyncio.create_task(self.trip(person))
            elif c.get("role") != "system":
                self.pending[conversation_id] = self.pending.get(conversation_id, 0) + text_size(c)

    async def on_cost(self, event: dict):
        """An app that made a Claude call the chat logs do not show reports its cost here."""
        usd = float((event.get("data") or {}).get("usd") or 0)
        if usd > 0:
            self.spent[False] += usd
            if self.jars[False].spend(min(usd, 1.0), time.time()) and not self.tripping:
                self.tripping = True
                asyncio.create_task(self.trip(False))

    async def publish_budget(self):
        jar, now = self.jars[False], time.time()
        left = min(jar.size, jar.level + (now - jar.at) * jar.rate)
        url = os.environ.get("HA_API", "http://supervisor/core/api") + "/states/" + BUDGET_SENSOR
        try:
            async with self.hub.session.post(url, headers={"Authorization": f"Bearer {self.hub.token}"}, json={
                    "state": round(0.0 if self.tripping else left, 4),
                    "attributes": {"unit_of_measurement": "USD", "friendly_name": "Claude budget, unattended calls"}}) as r:
                await r.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            log.debug("Could not publish the budget: %s", e)

    async def publisher(self):
        while True:
            await self.publish_budget()
            await asyncio.sleep(30)

    async def session(self):
        await self.hub.connect()
        state = self.load()
        if not self.started and (state.get("pipelines") or state.get("entries")):
            await self.restore(state)   # only when the app starts, never on a reconnect
        self.started = True
        await self.find_claude()
        self.watched = set()
        await self.hub.command("conversation/chat_log/subscribe_index", handler=self.on_index)
        await self.hub.command("subscribe_events", handler=self.on_cost, event_type="hearth_breaker_cost")
        ticking = asyncio.create_task(self.publisher())
        log.info("Watching Claude's spending (started by a person: $%.2f jar, $%.2f/h; nobody: $%.2f jar, $%.2f/h)",
                 self.jars[True].size, self.jars[True].rate * 3600, self.jars[False].size, self.jars[False].rate * 3600)
        try:
            await self.hub.wait_closed()
        finally:
            ticking.cancel()


async def amain():
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, os.environ.get("SUPERVISOR_TOKEN", ""),
                  os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        f = lambda k, d: float(os.environ.get(k) or d)
        breaker = Breaker(hub, data_dir,
                          started=(f("STARTED_JAR", 0.05), f("STARTED_REFILL", 0.20)),
                          unstarted=(f("UNSTARTED_JAR", 0.01), f("UNSTARTED_REFILL", 0.01)),
                          prices=Prices(prompt_tokens=int(f("PROMPT_TOKENS", 6251))))
        delay = 5
        while True:
            try:
                await breaker.session()
                delay = 5
            except Exception as e:
                log.warning("Connection lost (%s); retrying in %d s", e, delay)
            await hub.close()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())


if __name__ == "__main__":
    main()
