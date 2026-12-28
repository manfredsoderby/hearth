"""Take back: "undo", "stop everything" and "good" / "wrong" by voice, all on the hub.

An automation (voice.py writes it) hands the sentence to this app (event allegra_takeback); the app answers in
sensor.allegra_takeback, which the automation speaks. Nothing leaves the hub and nothing goes to Claude.

undo            names what her last request changed and asks first. It only undoes what it saw change.
stop everything stops what is ringing or playing at once, then asks before cancelling anything set for later.
good / wrong    stores the verdict with the request and her reply in one file on the hub, for tuning.

What she changed is worked out from the hub itself, so it is the same for a request the hub handled and one Claude
handled: the changes to devices and lists that happened while that Assist run was running.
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

log = logging.getLogger("takeback")

EVENT = "allegra_takeback"
SENSOR = "sensor.allegra_takeback"
LISTS = {"todo.alarms": "", "todo.reminders": "reminder", "todo.shopping_list": "shopping list",
         "todo.wanted_features": "wanted features list"}
DOMAINS = ("light", "switch", "fan", "media_player", "cover", "input_boolean")
NOT_DEVICES = ("input_boolean.alarm_ringing", "input_boolean.sunrise_running")
GRACE_S, MEDIA_GRACE_S = 5, 25     # a device (or music, which starts late) may report after her reply
PENDING_S = 120                    # how long "yes, undo it" is accepted
UNDO_S = 600                       # how far back "undo" reaches
RATE_S = 600                       # how far back "good" / "wrong" reaches
MUSIC_WORDS = re.compile(r"\b(play\w*|music|song|track|volume|louder|quieter|pause\w*|resume|mute\w*|skip|next|tv)\b", re.I)
PRIVATE = ("note that", "take a note", "make a note", "remember that", "remember this", "i put")

PATTERNS = (
    ("undo_yes", r"yes( please)? undo( it| that)?( please)?"),
    ("stop_yes", r"yes( please)? cancel (them|those|it all|all of them|everything)( please)?"),
    ("stop_all", r"(please )?(stop|cancel) everything( please| now)?"),
    ("timers_all", r"((can|could|would|will) you )?(please )?(cancel|stop|delete|clear|remove) "
                   r"((all|every)( of)?( the| my)? timers?|(the|my) timers)( please| now)?"),
    ("undo", r"((can|could|would|will) you )?(please )?(undo( that| it| this)?|undo (the |my |your )?last "
             r"(thing|action|one|change|command|request)( you did)?|undo what you( just)? did|"
             r"revert (that|it|this|the last change)|take (that|it) back)( please)?"),
    ("wrong", r"(no )?(that('s| is| was)? )?(wrong|not right|not what i (said|asked|meant))( answer)?"),
    ("good", r"(that('s| is| was) )?(good|right|correct|perfect)( answer| job| one)?"),
)


def normal(text):
    """Lower case, no punctuation, without "Allegra" in front."""
    t = re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower().replace("\u2019", "'"))
    return re.sub(r"^((hey|ok|okay) )?allegra ", "", " ".join(t.split()))


def kind_of(text):
    t = normal(text)
    return next((k for k, p in PATTERNS if re.fullmatch(p, t)), "")


def parse_ts(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read_run(events):
    """One finished Assist run: words, reply, path, start, end, whether it was spoken. None if not one."""
    words, start, end, reply, path, rtype, voice = "", None, None, "", "", "", False
    for e in events:
        data, typ = e.get("data") or {}, e.get("type")
        if typ == "run-start":
            start = parse_ts(e.get("timestamp"))
        elif typ == "stt-end":
            voice = True
            words = ((data.get("stt_output") or {}).get("text") or words).strip()
        elif typ == "intent-start":
            words = words or str(data.get("intent_input") or "").strip()
            start = start or parse_ts(e.get("timestamp"))
        elif typ == "intent-end":
            end = parse_ts(e.get("timestamp"))
            path = "local" if data.get("processed_locally") else "claude"
            response = (data.get("intent_output") or {}).get("response") or {}
            rtype = response.get("response_type") or ""
            reply = (((response.get("speech") or {}).get("plain") or {}).get("speech") or "").strip()
    if not words or end is None or start is None:
        return None
    return {"words": words, "reply": reply, "path": path, "type": rtype, "start": start, "end": end, "voice": voice}


def listing(parts):
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def plural(n, one, many=None):
    return f"{'one' if n == 1 else n} {one if n == 1 else many or one + 's'}"


def the(name):
    return name if re.match(r"(?i)(the |my |your )", name) or "'" in name else f"the {name}"


def clock(due, now):
    """'2026-12-29 07:00:00' or ISO -> 'at 7:00 tomorrow'."""
    ts = parse_ts(due)
    if ts is None:
        return ""
    d, today = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    days = (d.date() - today.date()).days
    day = "" if days == 0 else " tomorrow" if days == 1 else f" on {d.strftime('%A')}"
    return f"at {d.hour}:{d.minute:02d}{day}"


def worth(domain, state, attrs):
    """The part of a state that a request changes; anything else (positions, readings) is ignored."""
    if state in (None, "unavailable", "unknown"):
        return None
    out = {"state": state}
    if domain == "light" and state == "on":
        out.update({k: attrs.get(k) for k in ("brightness", "color_temp_kelvin", "rgb_color", "color_mode")})
    elif domain == "fan" and state == "on":
        out["preset_mode"] = attrs.get("preset_mode")
        if not attrs.get("preset_mode"):
            out["percentage"] = attrs.get("percentage")
    elif domain == "media_player":
        out["volume_level"] = attrs.get("volume_level")
        out["is_volume_muted"] = attrs.get("is_volume_muted")
    elif domain == "cover":
        out["current_position"] = attrs.get("current_position")
    return out


def reverse(entity, old, new):
    """(verb phrase, [service calls]) that puts entity back from new to old; None if there is no safe way back."""
    domain = entity.split(".")[0]
    target = {"entity_id": entity}

    def call(service, **data):
        return (service.split(".")[0], service.split(".")[1], {**target, **data})
    was, now = old["state"], new["state"]
    if domain == "media_player":
        calls, said = [], ""
        if old.get("volume_level") is not None and new.get("volume_level") not in (None, old["volume_level"]):
            said = "the volume change on"
            calls.append(call("media_player.volume_set", volume_level=old["volume_level"]))
        if old.get("is_volume_muted") is not None and new.get("is_volume_muted") not in (None, old["is_volume_muted"]):
            said = "muting" if new["is_volume_muted"] else "unmuting"
            calls.append(call("media_player.volume_mute", is_volume_muted=old["is_volume_muted"]))
        if now == "playing" and was != "playing":
            said, calls = "playing music on", calls + [call("media_player.media_pause")]
        elif was == "playing" and now in ("paused", "idle"):
            said, calls = "stopping the music on", calls + [call("media_player.media_play")]
        elif was == "off" and now != "off":
            said, calls = "turning on", calls + [call("media_player.turn_off")]
        elif now == "off" and was != "off":
            said, calls = "turning off", calls + [call("media_player.turn_on")]
        return (said, calls) if calls else None
    if domain == "cover":
        if old.get("current_position") is not None:
            return "moving", [call("cover.set_cover_position", position=old["current_position"])]
        return ("opening" if now in ("open", "opening") else "closing",
                [call("cover.close_cover" if now in ("open", "opening") else "cover.open_cover")])
    if was == "off" and now == "on":
        return "turning on", [call(f"{domain}.turn_off")]
    data = {}
    if domain == "light" and was == "on":
        if old.get("brightness") is not None:
            data["brightness"] = old["brightness"]
        mode = old.get("color_mode")
        if mode == "color_temp" and old.get("color_temp_kelvin"):
            data["color_temp_kelvin"] = old["color_temp_kelvin"]
        elif mode not in (None, "brightness", "onoff") and old.get("rgb_color"):
            data["rgb_color"] = list(old["rgb_color"])
    if was == "on" and now == "off":
        if domain == "fan" and old.get("preset_mode"):
            data["preset_mode"] = old["preset_mode"]
        return "turning off", [call(f"{domain}.turn_on", **data)]
    if was == "on" and now == "on":
        if domain == "light" and data:
            return "the change to", [call("light.turn_on", **data)]
        if domain == "fan" and old.get("preset_mode"):
            return "the change to", [call("fan.set_preset_mode", preset_mode=old["preset_mode"])]
        if domain == "fan" and old.get("percentage") is not None:
            return "the change to", [call("fan.set_percentage", percentage=old["percentage"])]
    return None


class Memory:
    """What changed lately: devices, list items, the Timers app's running timers. Kept in memory only."""

    def __init__(self, now=time.time):
        self.now = now
        self.devices = deque(maxlen=2000)   # (at, entity, old, new, by_a_person_on_a_screen)
        self.lists = deque(maxlen=200)      # (at, entity, "added"|"removed", item)
        self.timers = deque(maxlen=100)     # (at, name)
        self.items = {}                     # entity -> {uid: item}
        self.running = None

    def state_changed(self, data, context=None):
        entity = str(data.get("entity_id") or "")
        domain = entity.split(".")[0]
        old, new = data.get("old_state"), data.get("new_state")
        if domain not in DOMAINS or entity in NOT_DEVICES or not old or not new:
            return
        a = worth(domain, old.get("state"), old.get("attributes") or {})
        b = worth(domain, new.get("state"), new.get("attributes") or {})
        if a is None or b is None or a == b:
            return
        user = ((context or new.get("context") or {}).get("user_id"))
        self.devices.append((self.now(), entity, a, b, bool(user)))

    def list_items(self, entity, items):
        """A fresh copy of one list: note what appeared and what was taken off or ticked."""
        open_now = {i["uid"]: i for i in items or [] if i.get("status") != "completed"}
        before = self.items.get(entity)
        self.items[entity] = open_now
        if before is None:
            return
        for uid, item in open_now.items():
            if uid not in before:
                self.lists.append((self.now(), entity, "added", item))
        for uid, item in before.items():
            if uid not in open_now:
                self.lists.append((self.now(), entity, "removed", item))

    def running_timers(self, names):
        """names: what is running now, Timers app names and (name, list, id) of the speaker's own."""
        if self.running is not None:
            for name in names - self.running:
                self.timers.append((self.now(), name))
        self.running = set(names)

    def during(self, run, entities, groups):
        """The changes made while this run ran, as {"devices": {entity: (old, new)}, "lists": [], "timers": []}."""
        lo, hi = run["start"] - 1, run["end"] + GRACE_S
        media = bool(MUSIC_WORDS.search(f"{run['words']} {run['reply']}"))
        leaves = (set(entities) | {m for members in groups.values() for m in members}) - set(groups)
        devices = {}
        for at, entity, old, new, tapped in self.devices:
            is_media = entity.startswith("media_player.")
            if entity not in leaves or (is_media and not media) or (tapped and run["voice"]):
                continue
            if lo <= at <= (run["end"] + MEDIA_GRACE_S if is_media else hi):
                devices[entity] = (devices[entity][0] if entity in devices else old, new)
        return {"devices": devices,
                "lists": [(e, how, item) for at, e, how, item in self.lists if lo <= at <= hi],
                "timers": [n for at, n in self.timers if lo <= at <= hi + 3]}


def describe(changes, names, groups, now):
    """(what to say, what to do). Steps are ("call", domain, service, data) or ("timer", name)."""
    verbs, steps = {}, []
    for entity, (old, new) in changes["devices"].items():
        back = reverse(entity, old, new)
        if not back:
            continue
        verbs.setdefault(back[0], []).append(entity)
        steps += [("call", *c) for c in back[1]]
    said = []
    for verb, entities in verbs.items():
        left, shown = set(entities), []

        def leaves(e):
            return set().union(*map(leaves, groups[e])) if e in groups else {e}
        for group in sorted((g for g in groups if g in names), key=lambda g: -len(leaves(g))):
            if leaves(group) <= left:
                shown.append(names[group])
                left -= leaves(group)
        shown += [names.get(e, e.split(".")[1].replace("_", " ")) for e in entities if e in left]
        said.append(f"{verb} {listing([the(n) for n in shown])}")
    for entity, how, item in changes["lists"]:
        title, label = item.get("summary") or "something", LISTS[entity]
        if entity == "todo.alarms":
            kind = "wake-up" if title == "Wake-up" else "timer" if title.lower().startswith("timer") else "alarm"
            when = "" if kind == "timer" else " " + clock(item.get("due"), now)
            said.append(f"{'setting' if how == 'added' else 'cancelling'} the {kind}{when}".rstrip())
        elif how == "added":
            said.append(f"adding {title} to the {label}" if label != "reminder" else
                        f"the reminder to {title} {clock(item.get('due'), now)}".rstrip())
        else:
            said.append(f"removing {title} from the {label}" if label != "reminder" else
                        f"cancelling the reminder to {title}")
        if how == "added":
            steps.append(("call", "todo", "remove_item", {"entity_id": entity, "item": item["uid"]}))
        else:
            data = {"entity_id": entity, "item": title}
            if item.get("description"):
                data["description"] = item["description"]
            if item.get("due"):
                due = str(item["due"])
                data["due_datetime" if "T" in due else "due_date"] = due
            steps.append(("call", "todo", "add_item", data))
    for timer in changes["timers"]:
        name = timer[0] if isinstance(timer, tuple) else timer
        said.append(f"starting the {name} timer" if name else "starting the timer")
        steps.append(("native", *timer[1:]) if isinstance(timer, tuple) else ("timer", timer))
    return listing(said) if said else "", steps


class Feedback:
    """feedback.jsonl: one line per verdict. Rotated at max_bytes; holds at most twice that."""

    def __init__(self, path, max_bytes=1_000_000):
        self.path, self.max_bytes = Path(path), max_bytes

    def add(self, verdict, run, now):
        row = {"t": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"), "verdict": verdict,
               "asked_t": datetime.fromtimestamp(run["start"]).astimezone().isoformat(timespec="seconds"),
               "path": run["path"], "words": run["words"][:400], "reply": run["reply"][:800]}
        if any(re.search(rf"\b{p}\b", f"{run['words']} {run['reply']}", re.I) for p in PRIVATE):
            row["words"] = row["reply"] = "[private, not stored]"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists() and self.path.stat().st_size >= self.max_bytes:
            self.path.replace(self.path.with_name(self.path.stem + ".1" + self.path.suffix))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class Takeback:
    """The logic. hub supplies runs(), targets(), states(), call(), items(), running(), native_timers(),
    say_timer() and calendar_remove()."""

    def __init__(self, hub, memory, feedback, now=time.time):
        self.hub, self.memory, self.feedback, self.now = hub, memory, feedback, now
        self.pending_undo = None     # (expires, steps, words said, start of the run)
        self.undone = deque(maxlen=50)   # runs already undone, so they are not offered again
        self.pending_stop = None     # (expires, steps)

    async def answer(self, text):
        kind = kind_of(text)
        if kind not in ("undo_yes", "undo"):
            self.pending_undo = None
        if kind not in ("stop_yes", "stop_all"):
            self.pending_stop = None
        if not kind:
            return "I didn't understand that."
        return await getattr(self, "do_" + kind)()

    async def recent(self, seconds):
        """Finished runs of the last `seconds`, newest first, without the commands this app handles."""
        runs = await self.hub.runs()
        return sorted((r for r in runs if r and r["end"] >= self.now() - seconds and not kind_of(r["words"])),
                      key=lambda r: -r["start"])

    # -- undo --

    async def do_undo(self):
        names, groups = await self.hub.targets()
        for run in await self.recent(UNDO_S):
            if run["start"] in self.undone:
                continue
            if run["reply"].startswith("Added ") and "calendar" in run["reply"]:
                return await self.hub.calendar_remove()      # the calendar asks its own question
            what, steps = describe(self.memory.during(run, names, groups), names, groups, self.now())
            if steps:
                self.pending_undo = (self.now() + PENDING_S, steps, what, run["start"])
                return f"Undo {what}? Say: Allegra, yes undo it."
        return "I haven't changed anything in the last ten minutes that I can undo."

    async def do_undo_yes(self):
        pending, self.pending_undo = self.pending_undo, None
        if not pending or self.now() > pending[0]:
            return "There is nothing waiting to be undone."
        failed = await self.run_steps(pending[1])
        if not failed:
            self.undone.append(pending[3])
        return "I could not undo all of it." if failed else f"Undone: {pending[2]}."

    async def run_steps(self, steps):
        failed = 0
        for step in steps:
            try:
                if step[0] == "call":
                    await self.hub.call(*step[1:])
                elif step[0] == "timer":
                    await self.hub.say_timer(f"cancel the {step[1]} timer")
                elif step[0] == "native":
                    await self.hub.call("timer_list", "cancel_timer", {"entity_id": step[1], "timer_id": step[2]})
            except Exception as e:
                log.warning("A step failed: %s", type(e).__name__)
                failed += 1
        return failed

    # -- stop everything --

    async def do_stop_all(self):
        stopped, problems = [], 0
        states = await self.hub.states()
        if states.get("input_boolean.alarm_ringing", {}).get("state") == "on":
            problems += await self.run_steps([("call", "input_boolean", "turn_off",
                                               {"entity_id": "input_boolean.alarm_ringing"})])
            stopped.append("the ringing")
        if states.get("script.allegra_play_music_run", {}).get("state") == "on":
            problems += await self.run_steps([("call", "script", "turn_off",
                                               {"entity_id": "script.allegra_play_music_run"})])
        names, _ = await self.hub.targets()
        playing = [e for e in names if e.startswith("media_player.")
                   and states.get(e, {}).get("state") in ("playing", "buffering")]
        if playing:
            problems += await self.run_steps([("call", "media_player", "media_pause", {"entity_id": e})
                                              for e in playing])
            stopped.append("what was playing")
        waiting, steps = await self.later()
        if problems:
            reply = "I tried to stop things, but not everything answered."
        else:
            reply = f"Stopped {listing(stopped)}." if stopped else "Nothing was ringing or playing."
        if waiting:
            self.pending_stop = (self.now() + PENDING_S, steps)
            reply += f" Still set: {listing(waiting)}. Cancel those too? Say: Allegra, yes cancel them."
        return reply

    async def later(self):
        """Everything set for later, as (words, steps)."""
        waiting, steps = [], []
        now = self.now()
        wakes, alarms, timers = [], [], 0
        for item in await self.hub.items("todo.alarms"):
            title = item.get("summary") or ""
            if title == "Wake-up":
                wakes.append(item)
            elif title.lower().startswith("timer"):
                timers += 1
            else:
                alarms.append(item)
            steps.append(("call", "todo", "remove_item", {"entity_id": "todo.alarms", "item": item["uid"]}))
        for items, word in ((wakes, "wake-up"), (alarms, "alarm")):
            if len(items) == 1:
                waiting.append(f"{'a' if word == 'wake-up' else 'an'} {word} {clock(items[0].get('due'), now)}".rstrip())
            elif items:
                waiting.append(plural(len(items), word))
        count, more = await self.countdowns()
        steps += more
        if timers + count:
            waiting.append(plural(timers + count, "timer"))
        reminders = await self.hub.items("todo.reminders")
        if reminders:
            waiting.append(plural(len(reminders), "reminder"))
            steps += [("call", "todo", "remove_item", {"entity_id": "todo.reminders", "item": i["uid"]})
                      for i in reminders]
        return waiting, steps

    async def countdowns(self):
        """Running countdowns outside todo.alarms, as (how many, steps): the Timers app's and the speaker's own."""
        running, native = await self.hub.running(), await self.hub.native_timers()
        steps = [("timer", n) for n in sorted(running)] + [("native", e, i) for _, e, i in native]
        return len(steps), steps

    async def do_timers_all(self):
        _, steps = await self.countdowns()
        steps = [("call", "todo", "remove_item", {"entity_id": "todo.alarms", "item": i["uid"]})
                 for i in await self.hub.items("todo.alarms")
                 if (i.get("summary") or "").lower().startswith("timer")] + steps
        if not steps:
            return "There are no timers running."
        if await self.run_steps(steps):
            return "I could not cancel all the timers."
        return f"Cancelled {plural(len(steps), 'timer')}."

    async def do_stop_yes(self):
        pending, self.pending_stop = self.pending_stop, None
        if not pending or self.now() > pending[0]:
            return "There is nothing waiting to be cancelled."
        failed = await self.run_steps(pending[1])
        return "I could not cancel all of it." if failed else "Cancelled."

    # -- good / wrong --

    async def rate(self, verdict):
        runs = await self.recent(RATE_S)
        if not runs:
            return "There is nothing recent to rate."
        self.feedback.add(verdict, runs[0], self.now())
        return "Thanks, noted." if verdict == "good" else "Noted as wrong."

    async def do_good(self):
        return await self.rate("good")

    async def do_wrong(self):
        return await self.rate("wrong")


class Hub:
    """Home Assistant through the Supervisor proxy, plus the Timers app."""

    def __init__(self, session, token, base, ws_url, timers_url):
        self.session, self.base, self.ws_url, self.token = session, base.rstrip("/"), ws_url, token
        self.timers_url = timers_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {token}"}
        self.ws, self.msg_id, self.pending, self.handlers = None, 0, {}, {}
        self.queue = asyncio.Queue()

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30, max_msg_size=0)
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_required":
            raise ConnectionError("unexpected greeting")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")
        self.pending, self.handlers = {}, {}

    async def read(self):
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
                        try:
                            self.handlers[mid](item.get("event") or {})   # plain functions: order is kept
                        except Exception as e:
                            log.warning("Event handling failed: %s", type(e).__name__)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed"))

    async def command(self, ctype, handler=None, **fields):
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        if handler:
            self.handlers[mid] = handler
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, 10)
        if not res.get("success"):
            self.handlers.pop(mid, None)
            raise RuntimeError(f"{ctype}: {(res.get('error') or {}).get('message')}")
        return res.get("result")

    async def subscribe(self, memory):
        await self.command("subscribe_events", event_type=EVENT,
                           handler=lambda e: self.queue.put_nowait(e.get("data") or {}))
        await self.command("subscribe_events", event_type="state_changed",
                           handler=lambda e: memory.state_changed(e.get("data") or {}, e.get("context")))
        for entity in LISTS:
            try:
                await self.command("todo/item/subscribe", entity_id=entity,
                                   handler=lambda e, entity=entity: memory.list_items(entity, e.get("items")))
            except RuntimeError:
                log.warning("No list %s", entity)

    async def get(self, path):
        async with self.session.get(f"{self.base}/{path}", headers=self.headers) as r:
            r.raise_for_status()
            return await r.json()

    async def states(self):
        return {s["entity_id"]: s for s in await self.get("states")}

    async def targets(self):
        """(exposed devices {entity: name}, groups {entity: [members]})."""
        exposed = (await self.command("homeassistant/expose_entity/list")).get("exposed_entities") or {}
        states = await self.states()
        names = {e: states[e]["attributes"].get("friendly_name") or e for e, v in exposed.items()
                 if v.get("conversation") and e in states and e.split(".")[0] in DOMAINS}
        groups, todo = {}, list(names)
        while todo:
            e = todo.pop()
            members = states.get(e, {}).get("attributes", {}).get("entity_id")
            if isinstance(members, list) and members and e not in groups:
                groups[e] = members
                todo += members
        return names, groups

    async def runs(self):
        out = []
        listing_ = await self.command("assist_pipeline/pipeline/list")
        for pipe in listing_.get("pipelines", []):
            runs = await self.command("assist_pipeline/pipeline_debug/list", pipeline_id=pipe["id"])
            for run in runs.get("pipeline_runs", []):
                detail = await self.command("assist_pipeline/pipeline_debug/get", pipeline_id=pipe["id"],
                                            pipeline_run_id=run["pipeline_run_id"])
                out.append(read_run(detail.get("events", [])))
        return out

    async def native_timers(self):
        """(name, list, id) of the timers running or paused in Home Assistant's timer lists (voice timers)."""
        entities = [e for e in await self.states() if e.startswith("timer_list.")]
        out = []
        for entity in entities:
            try:
                result = await self.command("call_service", domain="timer_list", service="get_timers",
                                            target={"entity_id": entity}, return_response=True)
            except RuntimeError:
                log.warning("Could not read %s", entity)
                continue
            for t in ((result.get("response") or {}).get(entity) or {}).get("timers") or []:
                if t.get("status") in ("active", "paused"):
                    out.append((str(t.get("name") or ""), entity, t["timer_id"]))
        return out

    async def call(self, domain, service, data):
        await self.command("call_service", domain=domain, service=service, service_data=data)

    async def items(self, entity):
        try:
            result = await self.command("todo/item/list", entity_id=entity)
        except RuntimeError:
            return []
        return [i for i in result.get("items", []) if i.get("status") != "completed"]

    async def app(self, url, payload=None):
        kw = {"timeout": aiohttp.ClientTimeout(total=3)}
        async with (self.session.post(url, json=payload, **kw) if payload else self.session.get(url, **kw)) as r:
            r.raise_for_status()
            return await r.json()

    async def running(self):
        """Names of the timers running in the Timers app; none if the app isn't there."""
        try:
            data = await self.app(f"{self.timers_url}/api/timers")
            return {str(t["name"]) for t in data.get("running") or []}
        except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError, TypeError):
            return set()

    async def say_timer(self, text):
        await self.app(f"{self.timers_url}/api/say", {"text": text})

    async def calendar_remove(self):
        request = f"r{time.time()}"
        await self.command("fire_event", event_type="allegra_calendar",
                           event_data={"id": request, "text": "remove that from the calendar"})
        for _ in range(30):
            await asyncio.sleep(0.1)
            try:
                state = await self.get("states/sensor.allegra_calendar")
            except aiohttp.ClientError:
                continue
            if state.get("state") == request:
                return state["attributes"].get("speech") or "The calendar did not answer."
        return "The calendar did not answer."

    async def publish(self, request_id, speech):
        attrs = {"friendly_name": "Allegra undo answer", "icon": "mdi:undo", "speech": speech}
        async with self.session.post(f"{self.base}/states/{SENSOR}", headers=self.headers,
                                     json={"state": request_id, "attributes": attrs}) as r:
            r.raise_for_status()


async def handle(takeback, hub, data):
    request_id, text = str(data.get("id") or ""), str(data.get("text") or "")[:200]
    if not request_id or not text:
        return
    started = time.monotonic()
    try:
        speech = await takeback.answer(text)
    except Exception as e:     # say that it failed; the words stay out of the log
        log.warning("Request failed: %s", type(e).__name__)
        speech = "That didn't work just now."
    try:
        await hub.publish(request_id, speech)
    except aiohttp.ClientError as e:
        log.warning("Could not set %s: %s", SENSOR, type(e).__name__)
    log.info("%s answered in %d ms", kind_of(text) or "?", (time.monotonic() - started) * 1000)


async def run(session, env, feedback):
    hub = Hub(session, env["SUPERVISOR_TOKEN"], env.get("HA_API", "http://supervisor/core/api"),
              env.get("HA_WS", "ws://supervisor/core/websocket"),
              env.get("TIMERS_URL", "http://local-timers:8099"))
    await hub.connect()
    reader = asyncio.create_task(hub.read())
    memory = Memory()

    async def poll():
        while True:
            memory.running_timers(await hub.running() | set(await hub.native_timers()))
            await asyncio.sleep(2)
    poller = asyncio.create_task(poll())
    try:
        takeback = Takeback(hub, memory, feedback)
        await hub.subscribe(memory)
        log.info("Ready")
        while True:
            getter = asyncio.create_task(hub.queue.get())
            done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                raise ConnectionError("connection closed")
            await handle(takeback, hub, getter.result())
    finally:
        poller.cancel()
        reader.cancel()
        await hub.ws.close()


async def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(message)s")
    feedback = Feedback(Path("/share") / os.environ.get("FOLDER", "allegra-journal") / "feedback.jsonl")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        while True:
            try:
                await run(session, os.environ, feedback)
            except Exception as e:
                log.warning("Lost Home Assistant (%s); trying again in 10 s", type(e).__name__)
            await asyncio.sleep(10)


if __name__ == "__main__":
    asyncio.run(main())
