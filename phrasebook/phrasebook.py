"""Phrasebook: a record, on the hub, of every request Home Assistant couldn't handle locally and passed to Claude.

One line per request: when, the words as heard, whether a person started it (voice or typed Assist),
the home actions Claude ran (tool and arguments) and Claude's reply. Daily files
requests-YYYY-MM-DD.jsonl; files older than keep_days are deleted. Read-only towards Home Assistant.
The data stays on the hub and is never published (D-154, D-157). Nothing is sent to the Mac: when asked,
Claude reads the days through the app's page (Home Assistant login) and moves what is needed.
"""
import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from aiohttp import web

log = logging.getLogger("phrasebook")


def parse_ts(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def short(value, limit=400):
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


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




class Turn:
    """One request and everything that followed it, until Claude's final reply."""

    def __init__(self, conversation_id, user_content):
        self.conversation_id = conversation_id
        self.created = user_content.get("created")
        self.request = user_content.get("content") or ""
        self.actions, self.results = [], []
        self.claude = False


class Phrasebook:
    def __init__(self, hub, out_dir: Path, keep_days: int, now: float | None = None):
        self.hub, self.out_dir, self.keep_days = hub, out_dir, keep_days
        self.started_at = time.time() if now is None else now
        self.claude_ids: set = set()
        self.turns: dict = {}
        self.seen: set = set()
        self.watched: set = set()
        self.started_by: dict = {}
        self.written = 0

    async def find_claude(self):
        entries = await self.hub.command("config_entries/get", domain="anthropic")
        reg = await self.hub.command("config/entity_registry/list")
        self.claude_ids = {e["entity_id"] for e in reg or [] if e.get("platform") == "anthropic"}
        self.claude_ids |= {e["entry_id"] for e in entries or []}

    async def person_started(self, conversation_id) -> bool | None:
        """True when a voice or typed Assist run started the conversation; None if it couldn't be checked."""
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
        except RuntimeError:
            return None
        self.started_by[conversation_id] = found
        if len(self.started_by) > 500:
            self.started_by.pop(next(iter(self.started_by)))
        return found

    # -- turning chat-log entries into lines ------------------------------
    async def add(self, conversation_id, content: dict):
        if not isinstance(content, dict):
            return
        key = (conversation_id, str(content.get("created")), content.get("role"))
        if key in self.seen:
            return
        self.seen.add(key)
        if len(self.seen) > 20000:
            self.seen = set(list(self.seen)[-5000:])
        role = content.get("role")
        turn = self.turns.get(conversation_id)
        if role == "user":
            self.turns[conversation_id] = Turn(conversation_id, content)
        elif turn is None:
            return
        elif role == "assistant":
            if content.get("agent_id") not in self.claude_ids:
                self.turns.pop(conversation_id, None)   # handled locally: not a miss
                return
            turn.claude = True
            for call in content.get("tool_calls") or []:
                if isinstance(call, dict):
                    turn.actions.append({"tool": call.get("tool_name"), "args": call.get("tool_args")})
            if not content.get("tool_calls"):
                await self.finish(turn, content.get("content") or "")
                self.turns.pop(conversation_id, None)
        elif role == "tool_result":
            turn.results.append(short(content.get("tool_result") or content.get("result"), 200))

    async def finish(self, turn: Turn, reply: str):
        ts = parse_ts(turn.created) or time.time()
        if ts < self.started_at - 60:
            return   # history from before the app started: already past
        person = await self.person_started(turn.conversation_id)
        when = datetime.fromtimestamp(ts, timezone.utc).astimezone()
        line = {"time": when.isoformat(timespec="seconds"), "request": turn.request,
                "started_by_person": person, "actions": turn.actions, "results": turn.results,
                "reply": short(reply, 600), "conversation": turn.conversation_id}
        self.write(when, line)

    def write(self, when: datetime, line: dict):
        text = json.dumps(line, ensure_ascii=False, default=str) + "\n"
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            with open(self.out_dir / f"requests-{when:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            log.warning("Could not write to %s: %s", self.out_dir, e)
            return
        self.written += 1
        log.info("Recorded a request (%d actions) in %s; %d since start",
                 len(line.get("actions") or []), self.out_dir, self.written)
        self.prune(self.out_dir, when)

    def prune(self, folder: Path, now: datetime):
        """Delete day files older than keep_days, but only after the Mac has confirmed them (receipt marker
        /share/.received/<folder>.txt holds the last day the Mac pulled in full). Without a marker the hard
        limit (3 x keep_days) still protects the disk."""
        cutoff = (now - timedelta(days=self.keep_days)).strftime("%Y-%m-%d")
        hard = (now - timedelta(days=self.keep_days * 3)).strftime("%Y-%m-%d")
        received = received_through(folder)
        for p in folder.glob("requests-*.jsonl"):
            day = p.stem[len("requests-"):]
            if day < cutoff and (day <= received or day < hard):
                p.unlink(missing_ok=True)
                log.info("Deleted %s (older than %d days%s)", p.name, self.keep_days,
                         "" if day <= received else "; not confirmed by the Mac, hard limit")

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
            self.turns.pop(event.get("conversation_id"), None)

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

    async def session(self):
        await self.hub.connect()
        await self.find_claude()
        self.watched = set()
        await self.hub.command("conversation/chat_log/subscribe_index", handler=self.on_index)
        log.info("Recording requests that go to Claude into %s (kept %d days)", self.out_dir, self.keep_days)
        await self.hub.wait_closed()


HUB_FOLDER = "phrasebook-hub"
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def resolve_folder(setting: str) -> str:
    """Folder under /share. A setting inside the Mac share (macshare/...) is the old default: use the hub folder."""
    name = (setting or "").strip().strip("/")
    if not name or name.split("/")[0] == "macshare":
        return HUB_FOLDER
    return name


def received_through(folder: Path) -> str:
    """Last day (YYYY-MM-DD) the Mac confirmed it pulled in full; "" when there is no marker."""
    try:
        text = (folder.parent / ".received" / f"{folder.name}.txt").read_text().strip()
    except OSError:
        return ""
    return text if DAY.match(text) else ""


def make_app(out_dir: Path) -> web.Application:
    """Page for Home Assistant's ingress (admin login): which days exist, one day's lines as JSON Lines, and DELETE of one day."""
    def days() -> list[dict]:
        rows = []
        for p in sorted(out_dir.glob("requests-*.jsonl")):
            day = p.stem[len("requests-"):]
            if DAY.match(day):
                data = p.read_bytes()
                rows.append({"day": day, "requests": data.count(b"\n"), "bytes": len(data)})
        return rows

    async def index(request):
        rows = days()
        text = "Phrasebook: requests that went to Claude (kept on the hub)\n" + "".join(
            f"{r['day']}  {r['requests']} requests  api/day/{r['day']}\n" for r in rows) + ("" if rows else "none yet\n")
        return web.Response(text=text)

    async def api_days(request):
        return web.json_response(days())

    async def api_day(request):
        day = request.match_info["day"]
        path = out_dir / f"requests-{day}.jsonl"
        if not DAY.match(day) or not path.exists():
            raise web.HTTPNotFound(text="no such day")
        return web.Response(body=path.read_bytes(), content_type="text/plain", charset="utf-8")

    async def api_forget(request):
        """Delete one day's file (M's request: a person can always remove what was recorded). Ingress is admin-only."""
        day = request.match_info["day"]
        path = out_dir / f"requests-{day}.jsonl"
        if not DAY.match(day) or not path.exists():
            raise web.HTTPNotFound(text="no such day")
        path.unlink()
        log.info("Deleted the file for %s on request", day)
        return web.json_response({"deleted": day})

    async def api_forget_lines(request):
        """Delete single lines of one day (0-based, as api/day shows them): DELETE /api/lines/DAY?n=15,16,17.
        The file is rewritten without them (temp file, then rename). Ingress is admin-only."""
        day = request.match_info["day"]
        path = out_dir / f"requests-{day}.jsonl"
        if not DAY.match(day) or not path.exists():
            raise web.HTTPNotFound(text="no such day")
        try:
            drop = {int(x) for x in request.query.get("n", "").split(",") if x.strip() != ""}
        except ValueError:
            raise web.HTTPBadRequest(text="n must be numbers separated by commas")
        lines = path.read_bytes().splitlines(keepends=True)
        if not drop or min(drop) < 0 or max(drop) >= len(lines):
            raise web.HTTPBadRequest(text=f"n must be between 0 and {len(lines) - 1}")
        kept = [l for i, l in enumerate(lines) if i not in drop]
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(b"".join(kept))
        tmp.replace(path)
        log.info("Deleted %d line(s) from %s on request", len(drop), day)
        return web.json_response({"day": day, "deleted": len(drop), "left": len(kept)})

    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/api/days", api_days), web.get("/api/day/{day}", api_day),
                    web.delete("/api/day/{day}", api_forget), web.delete("/api/lines/{day}", api_forget_lines)])
    return app


async def amain():
    share = Path(os.environ.get("SHARE_ROOT", "/share"))
    out_dir = share / resolve_folder(os.environ.get("PHRASEBOOK_FOLDER", HUB_FOLDER))
    keep = int(os.environ.get("KEEP_DAYS") or 90)
    out_dir.mkdir(parents=True, exist_ok=True)
    runner = web.AppRunner(make_app(out_dir))
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("INGRESS_PORT", "8099"))).start()
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, os.environ.get("SUPERVISOR_TOKEN", ""), os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        book = Phrasebook(hub, out_dir, keep)
        delay = 5
        while True:
            try:
                await book.session()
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
