"""Context: what Allegra really said when she was interrupted.

Home Assistant does not say how far the Voice PE got in a spoken answer. This app watches two things on the hub:
the text of each answer (chat log) and the Voice PE's state changes. When an answer is cut off by the person speaking
(responding -> idle, then listening at once), it estimates how much was spoken, from how long the answer ran and
how fast Allegra speaks, and publishes it as one sensor, so the next turn can say "you had said about: ...".

The estimate is rounded DOWN to a whole word and a safety margin is taken off, so she claims less than she said,
never more. Nothing leaves the hub. The app only sets one sensor state (sensor.allegra_context).
"""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone

import aiohttp

log = logging.getLogger("context")

# measured 7 Dec 2026, 10 answers, 19-280 characters: duration = 0.33 s + 0.0578 s per character
START_DELAY = 0.33
SECONDS_PER_CHAR = 0.0578


def parse_ts(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def expected_seconds(text, start_delay=START_DELAY, seconds_per_char=SECONDS_PER_CHAR):
    return start_delay + seconds_per_char * len(text)


def spoken_part(text, elapsed, margin=1.0, start_delay=START_DELAY, seconds_per_char=SECONDS_PER_CHAR):
    """The part of `text` probably spoken after `elapsed` seconds, on a whole-word edge, with a safety margin.

    Returns None when the answer probably ran to its end (not an interrupt)."""
    if not text:
        return None
    if elapsed >= expected_seconds(text, start_delay, seconds_per_char) - 0.8:
        return None
    chars = int((elapsed - margin - start_delay) / seconds_per_char)
    if chars <= 0:
        return ""
    cut = text[:chars]
    if chars < len(text) and not text[chars].isspace():
        cut = cut.rsplit(None, 1)[0] if len(cut.split()) > 1 else ""
    return cut.strip()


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


class Publisher:
    """Sets one sensor state through Home Assistant's REST API (via the Supervisor proxy)."""

    def __init__(self, session, token, base, entity):
        self.session, self.token, self.base, self.entity = session, token, base.rstrip("/"), entity

    async def set(self, state, attributes):
        url = f"{self.base}/states/{self.entity}"
        attrs = {"friendly_name": "Allegra context", "icon": "mdi:message-reply-text", **attributes}
        try:
            async with self.session.post(url, json={"state": state, "attributes": attrs},
                                         headers={"Authorization": f"Bearer {self.token}"}) as r:
                if r.status not in (200, 201):
                    log.warning("Could not set %s: HTTP %s", self.entity, r.status)
        except aiohttp.ClientError as e:
            log.warning("Could not set %s: %s", self.entity, e)


class Context:
    def __init__(self, hub, publisher, satellite, margin=1.0, window=1.0, clear_after=180.0,
                 start_delay=START_DELAY, seconds_per_char=SECONDS_PER_CHAR, now=None):
        self.hub, self.pub, self.satellite = hub, publisher, satellite
        self.margin, self.window, self.clear_after = margin, window, clear_after
        self.start_delay, self.seconds_per_char = start_delay, seconds_per_char
        self.started_at = time.time() if now is None else now
        self.watched, self.seen = set(), set()
        self.last_reply = None            # (text, created_ts)
        self.state, self.state_since = None, 0.0
        self.responding_since = None
        self.reply_for_turn = None        # the text of the answer being spoken now (conversation answers only)
        self.idle_after_reply = None      # (time, elapsed, text) of the last responding -> idle of a conversation answer
        self.published_at = None
        self.interrupts = 0

    # -- the answers ------------------------------------------------------
    async def add(self, conversation_id, content):
        if not isinstance(content, dict) or content.get("role") != "assistant" or content.get("tool_calls"):
            return
        text = content.get("content")
        created = parse_ts(content.get("created")) or time.time()
        key = (conversation_id, str(content.get("created")))
        if not text or key in self.seen or created < self.started_at - 60:
            return
        self.seen.add(key)
        if len(self.seen) > 5000:
            self.seen = set(list(self.seen)[-1000:])
        self.last_reply = (text, created)

    # -- the Voice PE ---------------------------------------------------------
    async def on_state(self, new, at):
        """Called for every state change of the Voice PE satellite, with the time it happened."""
        old, since = self.state, self.state_since
        self.state, self.state_since = new, at
        if new == "responding":
            await self.clear()
            self.responding_since = at
            fresh = self.last_reply and 0 <= at - self.last_reply[1] <= 60
            # only an answer to a conversation (processing -> responding), not an announcement (idle -> responding)
            self.reply_for_turn = self.last_reply[0] if (old == "processing" and fresh) else None
        elif new == "idle" and old == "responding":
            if self.reply_for_turn and self.responding_since is not None:
                self.idle_after_reply = (at, at - self.responding_since, self.reply_for_turn)
            else:
                self.idle_after_reply = None
        elif new == "listening" and old == "idle" and self.idle_after_reply:
            idle_at, elapsed, text = self.idle_after_reply
            self.idle_after_reply = None
            if at - idle_at <= self.window:
                spoken = spoken_part(text, elapsed, self.margin, self.start_delay, self.seconds_per_char)
                if spoken is not None:
                    await self.publish(text, spoken, elapsed, at)
        else:
            self.idle_after_reply = None

    async def publish(self, full, spoken, elapsed, at):
        self.interrupts += 1
        self.published_at = at
        log.info("Interrupt after %.1f s: about %d of %d characters spoken", elapsed, len(spoken), len(full))
        await self.pub.set("interrupted", {
            "spoken": spoken[:600], "full": full[:1200], "seconds_spoken": round(elapsed, 1),
            "characters_spoken": len(spoken), "characters_total": len(full),
            "at": datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds"),
        })

    async def clear(self):
        if self.published_at is not None:
            self.published_at = None
            await self.pub.set("none", {})

    async def tick(self, now=None):
        now = time.time() if now is None else now
        if self.published_at is not None and now - self.published_at > self.clear_after:
            await self.clear()

    # -- watching -----------------------------------------------------------
    async def on_index(self, event):
        etype = event.get("event_type")
        if etype == "initial_state":
            for c in event.get("data") or []:
                await self.watch(c.get("conversation_id"), c.get("content"))
        elif etype == "created":
            await self.watch(event.get("conversation_id"), None)
        elif etype == "deleted":
            self.watched.discard(event.get("conversation_id"))

    async def watch(self, conversation_id, contents):
        if not conversation_id or conversation_id in self.watched:
            return
        self.watched.add(conversation_id)
        for c in contents or []:
            await self.add(conversation_id, c)

        async def handler(event, cid=conversation_id):
            etype, data = event.get("event_type"), event.get("data") or {}
            if etype == "initial_state":
                for c in data.get("content") or []:
                    await self.add(cid, c)
            elif etype == "content_added":
                await self.add(cid, data.get("content"))
            elif etype == "deleted":
                self.watched.discard(cid)

        try:
            await self.hub.command("conversation/chat_log/subscribe", handler=handler, conversation_id=conversation_id)
        except RuntimeError:
            self.watched.discard(conversation_id)

    async def on_trigger(self, event):
        trig = (event.get("variables") or {}).get("trigger") or {}
        to = trig.get("to_state") or {}
        new = to.get("state")
        if not new:
            return
        at = parse_ts(to.get("last_changed")) or time.time()
        await self.on_state(new, at)

    async def session(self):
        await self.hub.connect()
        self.watched, self.state, self.responding_since, self.idle_after_reply = set(), None, None, None
        await self.pub.set("none", {})
        await self.hub.command("subscribe_trigger", handler=self.on_trigger,
                               trigger={"platform": "state", "entity_id": self.satellite})
        await self.hub.command("conversation/chat_log/subscribe_index", handler=self.on_index)
        log.info("Watching %s; publishing sensor.allegra_context", self.satellite)
        ticker = asyncio.create_task(self._ticker())
        try:
            await self.hub.wait_closed()
        finally:
            ticker.cancel()

    async def _ticker(self):
        while True:
            await asyncio.sleep(10)
            await self.tick()


async def amain():
    satellite = os.environ.get("SATELLITE") or "assist_satellite.home_assistant_voice_0ad65f_assist_satellite"
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token, os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        pub = Publisher(session, token, os.environ.get("HA_API", "http://supervisor/core/api"), "sensor.allegra_context")
        ctx = Context(hub, pub, satellite,
                      margin=float(os.environ.get("MARGIN") or 1.0),
                      window=float(os.environ.get("WINDOW") or 1.0),
                      clear_after=float(os.environ.get("CLEAR_AFTER") or 180))
        delay = 5
        while True:
            try:
                await ctx.session()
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
