"""Journal: one file on the hub with every action Allegra took, and the last lines for her prompt.

Allegra sometimes denies an action she really took, because the action ran somewhere her next turn can't see:
the hub's local agent handled it (prefer-local), or it happened in another conversation. Journal writes each
action as one line (time | by | what | why) to /share/allegra-journal/journal.txt and publishes the last lines
as sensor.allegra_journal, so the Claude prompt can show them and she can tell the truth.

Where the actions come from (read-only towards Home Assistant):
  local   Assist runs the hub handled itself (pipeline debug runs, processed_locally, response action_done):
          what = the hub's reply and the entities it changed; why = the words as heard or typed.
  claude  Home actions Claude ran (tool calls in the chat logs, same method as Phrasebook): what = tool, arguments
          and outcome; why = the request of that turn. Read-only tools (GetLiveContext and the like) are skipped.
  other   Anything that fires the Home Assistant event `allegra_journal` with data {what, why, by}: automations,
          scripts and later Hearth apps (router, job inbox, cache). This is the one way in for new sources.

Two stores. journal.txt is what she sees (actions and what she said, lookups left out, a modest window in her
prompt). conversations.jsonl is for analysis: every request and its reply, local or Claude, with the path taken and
whether it worked, rotated by size so it can never grow without bound. She can look further back in both on request
(the allegra_journal_lookup event, answered in sensor.allegra_journal_lookup).

Nothing leaves the hub. The app writes its files under /share and sets two sensor states.
"""
import asyncio
import json
import logging
import os
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import aiohttp

log = logging.getLogger("journal")

EVENT = "allegra_journal"
LOOKUP_EVENT = "allegra_journal_lookup"
SENSOR = "sensor.allegra_journal"
LOOKUP_SENSOR = "sensor.allegra_journal_lookup"
READ_ONLY_TOOLS = ("GetLiveContext", "GetDateTime", "HassGetState", "HassGetWeather", "HassGetCurrentDate",
                   "HassGetCurrentTime", "todo_get_items", "trigger_sentence")


def tool_base(name):
    """llm__GetDateTime and homeassistant__GetLiveContext are the tools GetDateTime and GetLiveContext."""
    return str(name or "").rsplit("__", 1)[-1]


def parse_ts(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def clean(value, limit=160):
    """One field of a line: one line of text, no column bars, shortened."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.replace("|", "/").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


PRIVATE_PHRASES = "note that,take a note,make a note,remember that,remember this,i put"


def is_private(text, phrases):
    """True if the text holds one of the phrases as whole words. Such a line is never written or shown to Claude."""
    return any(re.search(rf"\b{re.escape(p)}\b", text, re.IGNORECASE) for p in phrases)


def make_line(at, by, what, why):
    when = datetime.fromtimestamp(at).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return f"{when} | {clean(by, 20) or '?'} | {clean(what) or '?'} | {clean(why) or '-'}"


def names(items):
    return ", ".join(str(i.get("name") or i.get("id")) for i in items or [] if isinstance(i, dict))


def outcome(result):
    """A tool result (or an intent response) in a few words: what succeeded, what failed, or the error."""
    if not isinstance(result, dict):
        return clean(result, 60) if result not in (None, "") else ""
    if result.get("error") or result.get("error_text"):
        return "error: " + clean(result.get("error_text") or result.get("error"), 80)
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    parts = []
    if names(data.get("success")):
        parts.append("done: " + names(data.get("success")))
    if names(data.get("failed")):
        parts.append("FAILED: " + names(data.get("failed")))
    if not parts and result.get("response_type") == "error":
        parts.append("error")
    return "; ".join(parts)


def describe_call(tool, args, result):
    """HassTurnOn name=Kitchen light, area=Kitchen -> done: Kitchen light"""
    args = args if isinstance(args, dict) else {}
    text = tool + (" " + ", ".join(f"{k}={clean(v, 40)}" for k, v in args.items()) if args else "")
    res = outcome(result)
    return f"{text} -> {res}" if res else text


def local_action(events):
    """One locally handled Assist run that changed something, as (time, what, why); None for anything else
    (a question answered, an error, a run Claude handled, a run not finished)."""
    words, at, end = "", None, None
    for e in events:
        data, typ = e.get("data") or {}, e.get("type")
        if typ == "run-start":
            at = parse_ts(e.get("timestamp"))
        elif typ == "stt-end":
            words = ((data.get("stt_output") or {}).get("text") or words).strip()
        elif typ == "intent-start":
            words = words or str(data.get("intent_input") or "").strip()
            at = at or parse_ts(e.get("timestamp"))
        elif typ == "intent-end":
            end = (data, parse_ts(e.get("timestamp")))
    if not end or not end[0].get("processed_locally"):
        return None
    response = (end[0].get("intent_output") or {}).get("response") or {}
    if response.get("response_type") != "action_done":
        return None
    speech = (((response.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
    res = outcome(response)
    what = " -> ".join(p for p in (speech or "action", res) if p)
    return (end[1] or at or time.time(), what, f'heard "{words}"' if words else "")


def exchange(events):
    """One finished Assist run as a dict for the analysis store, or None (not finished, or nobody said anything).
    path: local (the hub's own agent answered) or claude (the fall-through agent). ok: it worked."""
    words, at, end, err, engine, voice = "", None, None, None, "", False
    for e in events:
        data, typ = e.get("data") or {}, e.get("type")
        if typ == "run-start":
            at = parse_ts(e.get("timestamp"))
        elif typ == "stt-end":
            voice = True
            words = ((data.get("stt_output") or {}).get("text") or words).strip()
        elif typ == "intent-start":
            words = words or str(data.get("intent_input") or "").strip()
            engine = str(data.get("engine") or "")
            at = at or parse_ts(e.get("timestamp"))
        elif typ == "intent-end":
            end = (data, parse_ts(e.get("timestamp")))
        elif typ == "error":
            err = data.get("code") or data.get("message") or "error"
    if not words:
        return None   # a wake word with no words, or a ping
    if not end:
        if err and at is not None:
            return {"at": at, "via": "voice" if voice else "text", "path": "?", "engine": engine, "words": words,
                    "reply": "", "type": "error", "ok": False, "what": f"error: {clean(err, 60)}", "ms": None}
        return None
    data = end[0]
    response = (data.get("intent_output") or {}).get("response") or {}
    rtype = response.get("response_type") or ""
    speech = (((response.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
    failed = bool(names((response.get("data") or {}).get("failed")))
    return {"at": end[1] or at or time.time(), "via": "voice" if voice else "text",
            "path": "local" if data.get("processed_locally") else "claude", "engine": engine, "words": words,
            "reply": speech, "type": rtype, "ok": rtype != "error" and not failed, "what": outcome(response),
            "ms": round((end[1] - at) * 1000) if end[1] and at else None}


def read_only(ex):
    """A lookup that changed nothing (time, weather, a state): kept in the analysis store, left out of her window."""
    return ex["ok"] and ex["type"] == "query_answer" and ex["path"] == "local"


class Archive:
    """conversations.jsonl: one JSON line per request and reply, for data analysis. Bounded: the file is rotated
    to conversations.1.jsonl at max_bytes, and the old .1 file is replaced, so it never holds more than 2 x max_bytes."""

    def __init__(self, path, max_bytes=4_000_000, private=PRIVATE_PHRASES):
        self.path, self.max_bytes = Path(path), max_bytes
        self.private = [p.strip() for p in private.split(",") if p.strip()]

    @property
    def old(self):
        return self.path.with_name(self.path.stem + ".1" + self.path.suffix)

    def add(self, ex):
        row = {"t": datetime.fromtimestamp(ex["at"]).astimezone().isoformat(timespec="seconds"),
               "via": ex["via"], "path": ex["path"], "engine": ex["engine"], "ok": ex["ok"], "type": ex["type"],
               "ms": ex["ms"], "what": clean(ex["what"], 300), "words": clean(ex["words"], 400),
               "reply": clean(ex["reply"], 800)}
        if is_private(f"{ex['words']} {ex['reply']}", self.private):
            row["words"] = row["reply"] = "[private, not stored]"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
                self.path.replace(self.old)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("Could not write to %s: %s", self.path, e)

    def rows(self):
        for p in (self.old, self.path):
            try:
                with open(p, encoding="utf-8") as f:
                    for line in f:
                        try:
                            yield json.loads(line)
                        except ValueError:
                            continue
            except OSError:
                continue


def parse_when(value):
    """'2026-12-15 08:00' or ISO text (hub local time unless it has an offset) -> epoch seconds, or None."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00")).astimezone().timestamp()
    except ValueError:
        return None


def search(archive, journal_path, query="", hours=0, limit=8, since=None, until=None):
    """Look back through every request and reply and through the journal's other lines (Claude's tool calls, events
    from other apps). Time: hours = only the last N hours; since / until = a range (local time text). Words: all words
    must appear; if none match every word, the entries matching most words. Result: up to `limit` lines, oldest first,
    each with its time, what was heard, what she said, and FAILED where it failed."""
    limit = max(1, min(int(limit or 8), 20))
    terms = [t for t in re.split(r"\W+", (query or "").lower()) if t]
    lo = parse_when(since) or (time.time() - float(hours) * 3600 if hours else 0)
    hi = parse_when(until) or float("inf")
    pool = []   # (time, text to match, shown line)
    for row in archive.rows():
        try:
            t = datetime.fromisoformat(row["t"]).timestamp()
        except (KeyError, ValueError):
            continue
        mark = "" if row.get("ok", True) else " [FAILED]"
        shown = (f"{row['t'][:16].replace('T', ' ')} | {row.get('path')} | heard \"{clean(row.get('words'), 120)}\" | "
                 f"said \"{clean(row.get('reply'), 240)}\"{mark}")
        pool.append((t, f"{row.get('words', '')} {row.get('reply', '')} {row.get('what', '')}".lower(), shown))
    try:
        journal_lines = Path(journal_path).read_text(encoding="utf-8").splitlines() if journal_path else []
    except OSError:
        journal_lines = []
    for line in journal_lines:
        parts = line.split(" | ")
        if len(parts) < 3 or parts[1] == "local" or parts[2].startswith("said:"):
            continue   # local actions and replies are in the archive already, with their answers
        try:
            t = datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S").astimezone().timestamp()
        except ValueError:
            continue
        pool.append((t, line.lower(), line[:16] + line[19:]))
    pool = [x for x in pool if lo <= x[0] <= hi]
    if terms:
        scored = [(sum(term in blob for term in terms), t, shown) for t, blob, shown in pool]
        best = max((n for n, _, _ in scored), default=0)
        need = len(terms) if best == len(terms) else best
        pool = [(t, "", shown) for n, t, shown in scored if n == need and n > 0]
    pool.sort(key=lambda x: x[0])
    return [shown for _, _, shown in pool[-limit:]]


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


class Publisher:
    """Sets one sensor state through Home Assistant's REST API (via the Supervisor proxy)."""

    def __init__(self, session, token, base, entity):
        self.session, self.token, self.base, self.entity = session, token, base.rstrip("/"), entity

    async def set(self, state, attributes):
        url = f"{self.base}/states/{self.entity}"
        attrs = {"friendly_name": "Allegra journal", "icon": "mdi:notebook-outline", **attributes}
        try:
            async with self.session.post(url, json={"state": state, "attributes": attrs},
                                         headers={"Authorization": f"Bearer {self.token}"}) as r:
                if r.status not in (200, 201):
                    log.warning("Could not set %s: HTTP %s", self.entity, r.status)
        except aiohttp.ClientError as e:
            log.warning("Could not set %s: %s", self.entity, e)


class Journal:
    """The file and the sensor. record() is the only way to write; every source calls it."""

    def __init__(self, path: Path, publisher, recent=5, keep_lines=10000, private=PRIVATE_PHRASES, recent_chars=1200):
        self.private = [p.strip() for p in private.split(",") if p.strip()]
        self.path, self.pub, self.keep_lines = Path(path), publisher, keep_lines
        self.recent_chars = recent_chars   # the window in her prompt never exceeds this many characters
        self.last_said = ""                # the newest line where she said something, of any kind
        self.recent = deque(maxlen=recent)
        self.lines = 0
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        self.lines += 1
                        self.recent.append(line.rstrip("\n"))
        except OSError:
            pass

    async def record(self, by, what, why="", at=None, said=False):
        if is_private(f"{what} {why}", self.private):
            return
        line = make_line(time.time() if at is None else at, by, what, why)
        if said:
            self.last_said = line
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError as e:
            log.warning("Could not write to %s: %s", self.path, e)
        self.lines += 1
        self.recent.append(line)
        log.info("%s", line)
        if self.lines > self.keep_lines * 1.1:
            self.trim()
        await self.publish()

    def trim(self):
        """Keep the newest keep_lines lines (temp file, then rename)."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines(keepends=True)[-self.keep_lines:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(lines), encoding="utf-8")
            tmp.replace(self.path)
            self.lines = len(lines)
        except OSError as e:
            log.warning("Could not trim %s: %s", self.path, e)

    def window(self):
        """The newest lines that fit recent_chars, oldest first."""
        out, size = [], 0
        for line in reversed(self.recent):
            size += len(line) + 1
            if out and size > self.recent_chars:
                break
            out.append(line)
        return out[::-1]

    async def publish(self):
        shown = self.window()
        last = shown[-1] if shown else ""
        await self.pub.set(last[:19] if last else "empty", {
            "recent": "\n".join(shown) if shown else "nothing yet",
            "lines": len(shown),
            "last_said": self.last_said or "nothing yet",
            "chars": sum(len(l) + 1 for l in shown),
        })


class Watcher:
    """Feeds the journal from the hub: local Assist runs, Claude's tool calls, and allegra_journal events."""

    def __init__(self, hub, journal, satellites=(), skip_tools=READ_ONLY_TOOLS, poll=5.0, now=None, archive=None,
                 lookup_pub=None):
        self.hub, self.journal, self.satellites, self.poll = hub, journal, list(satellites), poll
        self.archive, self.lookup_pub = archive, lookup_pub
        self.skip_tools = {tool_base(t) for t in skip_tools}
        self.started_at = time.time() if now is None else now
        self.claude_ids = set()
        self.watched, self.seen, self.seen_runs = set(), set(), set()
        self.requests = {}      # conversation_id -> the words of its current turn
        self.calls = {}         # conversation_id -> {tool_call_id: (tool, args)} waiting for their results
        self.reading = asyncio.Lock()

    def fresh(self, ts):
        return ts is None or ts >= self.started_at - 60   # older entries are history from before the app started

    # -- Claude: tool calls in the chat logs -------------------------------
    async def find_claude(self):
        entries = await self.hub.command("config_entries/get", domain="anthropic")
        reg = await self.hub.command("config/entity_registry/list")
        self.claude_ids = {e["entity_id"] for e in reg or [] if e.get("platform") == "anthropic"}
        self.claude_ids |= {e["entry_id"] for e in entries or []}

    async def add(self, conversation_id, content):
        if not isinstance(content, dict):
            return
        role = content.get("role")
        key = (conversation_id, str(content.get("created")), role)
        if key in self.seen:
            return
        self.seen.add(key)
        if len(self.seen) > 20000:
            self.seen = set(list(self.seen)[-5000:])
        if role == "user":
            self.requests[conversation_id] = content.get("content") or ""
            self.calls.pop(conversation_id, None)
        elif role == "assistant" and content.get("agent_id") in self.claude_ids:
            if not self.fresh(parse_ts(content.get("created"))):
                return
            waiting = self.calls.setdefault(conversation_id, {})
            for i, call in enumerate(content.get("tool_calls") or []):
                if isinstance(call, dict) and tool_base(call.get("tool_name")) not in self.skip_tools:
                    waiting[call.get("id") or f"#{len(waiting)}.{i}"] = (call.get("tool_name"), call.get("tool_args"))
        elif role == "tool_result":
            waiting = self.calls.get(conversation_id) or {}
            cid = content.get("tool_call_id")
            if cid not in waiting:   # no id to pair by: the oldest waiting call of the same tool
                name = content.get("tool_name")
                cid = next((k for k, (tool, _) in waiting.items() if not name or tool_base(tool) == tool_base(name)), None)
            if cid is None:
                return   # a read-only tool, or a call from before the app started
            tool, args = waiting.pop(cid)
            result = content.get("tool_result", content.get("result"))
            why = self.requests.get(conversation_id, "")
            await self.journal.record("claude", describe_call(tool, args, result), f'asked "{why}"' if why else "",
                                      parse_ts(content.get("created")))

    async def on_index(self, event):
        etype = event.get("event_type")
        if etype == "initial_state":
            for c in event.get("data") or []:
                await self.watch(c.get("conversation_id"), c.get("content"))
        elif etype == "created":
            await self.watch(event.get("conversation_id"), None)
        elif etype == "deleted":
            cid = event.get("conversation_id")
            self.watched.discard(cid)
            self.requests.pop(cid, None)
            self.calls.pop(cid, None)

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

    # -- local: Assist runs the hub handled itself ------------------------------
    async def read_runs(self):
        async with self.reading:
            listing = await self.hub.command("assist_pipeline/pipeline/list")
            for pipe in listing.get("pipelines", []):
                runs = await self.hub.command("assist_pipeline/pipeline_debug/list", pipeline_id=pipe["id"])
                for run in runs.get("pipeline_runs", []):
                    rid = run.get("pipeline_run_id")
                    if not rid or rid in self.seen_runs or not self.fresh(parse_ts(run.get("timestamp"))):
                        continue
                    detail = await self.hub.command("assist_pipeline/pipeline_debug/get",
                                                    pipeline_id=pipe["id"], pipeline_run_id=rid)
                    events = detail.get("events", [])
                    if not any(e.get("type") in ("intent-end", "run-end", "error") for e in events):
                        continue   # still thinking; read it next time
                    self.seen_runs.add(rid)
                    if not self.fresh(next((parse_ts(e.get("timestamp")) for e in events), None)):
                        continue
                    await self.log_run(events)
            if len(self.seen_runs) > 5000:
                self.seen_runs = set(list(self.seen_runs)[-1000:])

    async def log_run(self, events):
        """One finished run: always into the analysis store; into her window unless it was a read-only lookup."""
        ex = exchange(events)
        if not ex:
            return
        if self.archive:
            self.archive.add(ex)
        if read_only(ex):
            self.journal.last_said = make_line(ex["at"], "local", f'said: {ex["reply"]}', f'heard "{ex["words"]}"')
            await self.journal.publish()
            return
        words = f'heard "{ex["words"]}"'
        if ex["path"] == "local" and ex["ok"]:
            found = local_action(events)
            if found:
                await self.journal.record("local", found[1], found[2], found[0], said=True)
                return
        said = f'said: {ex["reply"]}' if ex["reply"] else "said nothing"
        if not ex["ok"]:
            said = f'FAILED ({ex["what"] or ex["type"]}); ' + said
        await self.journal.record(ex["path"] if ex["path"] != "?" else "local", said, words, ex["at"], said=True)

    async def on_lookup(self, event):
        """She asks to look further back: answer in sensor.allegra_journal_lookup (state = a fresh stamp)."""
        data = event.get("data") or {}
        if not self.archive or not self.lookup_pub:
            return
        try:
            hours = float(data.get("hours") or 0)
        except (TypeError, ValueError):
            hours = 0
        hits = search(self.archive, self.journal.path, str(data.get("query") or ""), hours, data.get("limit") or 8,
                      since=data.get("since"), until=data.get("until"))
        result = "\n".join(hits) if hits else "nothing found"
        await self.lookup_pub.set(str(time.time()), {"result": result, "query": clean(data.get("query"), 80)})

    async def on_satellite(self, event):
        """The Voice PE changed state (e.g. processing -> responding): its run has its intent result, read it now,
        before the person's next sentence reaches Claude."""
        await asyncio.sleep(0.3)
        await self.read_runs()

    # -- everything else: the allegra_journal event ------------------------------
    async def on_event(self, event):
        data = event.get("data") or {}
        if not data.get("what"):
            log.warning("Ignored an %s event without 'what'", EVENT)
            return
        await self.journal.record(data.get("by") or "other", data["what"], data.get("why") or "",
                                  parse_ts(event.get("time_fired")))

    # -- the connection -----------------------------------------------------------
    async def session(self):
        await self.hub.connect()
        self.watched = set()
        await self.find_claude()
        await self.journal.publish()
        await self.hub.command("subscribe_events", handler=self.on_event, event_type=EVENT)
        await self.hub.command("subscribe_events", handler=self.on_lookup, event_type=LOOKUP_EVENT)
        await self.hub.command("conversation/chat_log/subscribe_index", handler=self.on_index)
        if self.satellites:
            await self.hub.command("subscribe_trigger", handler=self.on_satellite,
                                   trigger={"platform": "state", "entity_id": self.satellites})
        log.info("Writing Allegra's actions to %s; last lines in %s", self.journal.path, SENSOR)
        poller = asyncio.create_task(self._poller())
        try:
            await self.hub.wait_closed()
        finally:
            poller.cancel()

    async def _poller(self):
        while True:
            try:
                await self.read_runs()
            except Exception as e:
                log.debug("Could not read the Assist runs: %s", e)
            await asyncio.sleep(self.poll)


def split_list(text):
    return [p.strip() for p in (text or "").split(",") if p.strip()]


async def amain():
    share = Path(os.environ.get("SHARE_ROOT", "/share"))
    folder = (os.environ.get("JOURNAL_FOLDER") or "allegra-journal").strip().strip("/")
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    skip = os.environ.get("SKIP_TOOLS")
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token, os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        pub = Publisher(session, token, os.environ.get("HA_API", "http://supervisor/core/api"), SENSOR)
        lookup_pub = Publisher(session, token, os.environ.get("HA_API", "http://supervisor/core/api"), LOOKUP_SENSOR)
        private = os.environ.get("PRIVATE_PHRASES", PRIVATE_PHRASES)
        journal = Journal(share / folder / "journal.txt", pub,
                          recent=int(os.environ.get("RECENT_LINES") or 5),
                          keep_lines=int(os.environ.get("KEEP_LINES") or 10000),
                          private=private, recent_chars=int(os.environ.get("RECENT_CHARS") or 1200))
        archive = Archive(share / folder / "conversations.jsonl",
                          max_bytes=int(float(os.environ.get("ARCHIVE_MB") or 4) * 1_000_000), private=private)
        watcher = Watcher(hub, journal, satellites=split_list(os.environ.get("SATELLITES")),
                          archive=archive, lookup_pub=lookup_pub,
                          skip_tools=split_list(skip) if skip is not None else READ_ONLY_TOOLS,
                          poll=float(os.environ.get("POLL_SECONDS") or 5))
        delay = 5
        while True:
            try:
                await watcher.session()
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
