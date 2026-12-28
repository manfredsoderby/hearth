"""Calendar: the home's shared calendar by voice, kept on the hub.

The events live in Home Assistant's own local calendars (one per person and one shared), so both phones see and edit
them in the Home Assistant app. This app only does the voice part: the automations in voice.yaml hand it the sentence
(event allegra_calendar), it reads or writes those calendars and puts the answer in sensor.allegra_calendar, which
the automation speaks. Nothing leaves the hub, nothing goes to Claude, and no words are written to its log.

Calendar entries are information only. They never say that the home is empty and nothing is switched by them.
"""
import asyncio
import json
import logging
import os
import re
import time as clock
from datetime import date, datetime, time, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp

from parse import parse

log = logging.getLogger("calendar")

EVENT = "allegra_calendar"
SENSOR = "sensor.allegra_calendar"
SPEAKER = "sensor.voice_id_speaker"
MARK = "❗ "               # in front of an important event's name
PENDING_S = 120            # how long "yes, remove it" is accepted
SPEAKER_S = 60             # how old the voice check may be
MAX_SAID = 5               # events read out before "and N more"


def say_time(t: time):
    if (t.hour, t.minute) == (12, 0):
        return "noon"
    if (t.hour, t.minute) == (0, 0):
        return "midnight"
    part = "in the morning" if t.hour < 12 else "in the afternoon" if t.hour < 18 else "in the evening"
    return f"{t.hour % 12 or 12}{f':{t.minute:02d}' if t.minute else ''} {part}"


def say_day(d: date, today: date, short=False):
    nth = f"{d.day}{'th' if 10 <= d.day % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(d.day % 10, 'th')}"
    full = f"{d.strftime('%A')} the {nth}"
    if (d.year, d.month) != (today.year, today.month):
        full += f" of {d.strftime('%B')}" + (f" {d.year}" if d.year != today.year and (d - today).days > 300 else "")
    if d == today:
        return "today"
    if d == today + timedelta(1):
        return "tomorrow" if short else f"tomorrow, {full}"
    return full


def listing(parts):
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def read_event(raw, entity, tz):
    """One event from the calendar API as a dict with local start and end."""
    def when(v):
        if "date" in v:
            return datetime.combine(date.fromisoformat(v["date"]), time(0), tz), True
        return datetime.fromisoformat(v["dateTime"]).astimezone(tz), False
    start, all_day = when(raw["start"])
    end, _ = when(raw["end"])
    title = raw.get("summary") or "something without a name"
    return {"title": title.removeprefix(MARK), "important": title.startswith(MARK), "start": start, "end": end,
            "all_day": all_day, "entity": entity, "uid": raw.get("uid"), "rid": raw.get("recurrence_id"),
            "repeats": bool(raw.get("rrule") or raw.get("recurrence_id"))}


class Calendar:
    """The logic. hub supplies events(entity, start, end), create(entity, event), delete(entity, uid, rid)
    and speaker()."""

    def __init__(self, hub, people: dict, shared: str, tz, now=None):
        self.hub, self.people, self.shared, self.tz = hub, people, shared, tz
        self.now = now or (lambda: datetime.now(tz))
        self.pending = None    # (expires, events to delete, words)
        self.last_added = None

    # -- who --

    def person(self, name):
        return next((p for p in self.people if p.lower() == (name or "").lower()), "")

    async def resolve(self, who):
        """The request's who -> (person name or "", speaker unknown)."""
        if who == "me":
            name = self.person(await self.hub.speaker())
            return name, not name
        return self.person(who), False

    def calendars(self, who, name):
        """The calendars that count for a question."""
        if name:
            return [self.people[name], self.shared]
        return [*self.people.values(), self.shared]

    def owner(self, entity, asker=""):
        name = next((p for p, e in self.people.items() if e == entity), "")
        return "" if not name or name == asker else f"{name}'s "

    async def events(self, entities, start, end):
        out = []
        for entity in entities:
            out += [read_event(e, entity, self.tz) for e in await self.hub.events(entity, start, end)]
        return sorted(out, key=lambda e: (e["start"], not e["all_day"], e["title"]))

    def midnight(self, d):
        return datetime.combine(d, time(0), self.tz)

    # -- the entry point --

    async def answer(self, text):
        req = parse(text, self.now(), tuple(self.people))
        if req.kind != "confirm":
            self.pending = None
        return await getattr(self, "do_" + req.kind)(req)

    async def do_add(self, req):
        if req.problem:
            return req.problem
        today = self.now().date()
        name, unknown = await self.resolve(req.who)
        entity = self.people.get(name, self.shared)
        event = {"summary": (MARK if req.important else "") + req.title}
        if req.start and not req.end_day:
            start = datetime.combine(req.day, req.start, self.tz)
            if req.end:
                end = datetime.combine(req.day, req.end, self.tz)
                if end <= start:
                    end += timedelta(1)
            else:
                end = start + timedelta(minutes=req.minutes or 60)
            event.update(dtstart=start.isoformat(), dtend=end.isoformat())
            when = f"{say_day(req.day, today)}, at {say_time(req.start)}"
            if req.end or req.minutes:
                when = f"{say_day(req.day, today)}, from {say_time(start.time())} to {say_time(end.time())}"
            first, last = start, end
        else:
            end_day = (req.end_day or req.day) + timedelta(1)     # the end of an all-day event is the day after
            event.update(dtstart=req.day.isoformat(), dtend=end_day.isoformat())
            when = (f"from {say_day(req.day, today)} to {say_day(req.end_day, today)}" if req.end_day
                    else f"all day {say_day(req.day, today)}")
            first, last = self.midnight(req.day), self.midnight(end_day)
        if req.rrule:
            event["rrule"] = req.rrule

        clashes = []
        if not event.get("rrule") and req.start:
            clashes = [e for e in await self.events(self.calendars("", name), first, last)
                       if not e["all_day"] and e["start"] < last and e["end"] > first]
        await self.hub.create(entity, event)
        self.last_added = (entity, event["summary"], first, last)

        where = f"{name}'s calendar" if name else "the shared calendar"
        reply = f"Added {req.title}, {when}{', ' + req.repeat if req.repeat else ''}, to {where}."
        if unknown:
            reply = f"I couldn't tell who was speaking. {reply}"
        if req.important:
            reply += " Marked important."
        if clashes:
            c = clashes[0]
            reply += f" Note that {self.owner(c['entity'])}{c['title']} is at the same time."
        return reply

    def describe(self, e, asker, with_day):
        today = self.now().date()
        out = f"{self.owner(e['entity'], asker)}{e['title']}"
        if with_day:
            out += f" {say_day(e['start'].date(), today, short=True)}"
        if e["all_day"]:
            days = (e["end"].date() - e["start"].date()).days
            if days > 1:
                out += f" until {say_day(e['end'].date() - timedelta(1), today, short=True)}"
            elif not with_day:
                out += " all day"
        else:
            out += f" at {say_time(e['start'].time())}"
        return out

    def window(self, req):
        """(first moment, last moment, how to say it) for a question."""
        now = self.now()
        today = now.date()
        monday = today - timedelta(today.weekday())
        if req.span.endswith("week") and not req.span.endswith("weekend"):
            a = today if req.span == "week" else monday + timedelta(7)
            b = monday + timedelta(7 if req.span == "week" else 14)
            label = "this week" if req.span == "week" else "next week"
        elif req.span.endswith("weekend"):
            a = monday + timedelta(12 if req.span.startswith("next") else 5)
            b = a + timedelta(2)
            a = max(a, today)
            label = "next weekend" if req.span.startswith("next") else "this weekend"
        elif req.span.endswith("month"):
            y, m = today.year, today.month
            if req.span.startswith("next"):
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            a = max(date(y, m, 1), today)
            b = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
            label = "next month" if req.span.startswith("next") else "this month"
        elif req.day:
            a, b, label = req.day, req.day + timedelta(1), say_day(req.day, today)
        elif req.start:
            a, b, label = today, today + timedelta(1), "today"
        else:
            days = 90 if req.span == "next" else 7
            a, b, label = today, today + timedelta(days), "in the next seven days"
        return max(self.midnight(a), now), self.midnight(b), label

    async def do_query(self, req):
        name, unknown = await self.resolve(req.who)
        first, last, label = self.window(req)
        if first >= last:
            first = self.midnight(last.date() - timedelta(1))
        events = await self.events(self.calendars(req.who, name), first, last)
        if req.start:
            at = datetime.combine(first.date(), req.start, self.tz)
            events = [e for e in events if e["start"] <= at < e["end"]]
        if req.span == "next":
            upcoming = [e for e in events if e["start"] >= self.now()] or events
            if not upcoming:
                return "There is nothing coming up in the calendar."
            return f"Next is {self.describe(upcoming[0], name, True)}."
        if not events:
            return f"There is nothing in the calendar {label}." if label != "in the next seven days" \
                else "There is nothing in the calendar for the next seven days."
        with_day = not req.day and not (req.start and not req.span)
        groups = {}       # a repeating event at the same time of day is said once, with its days
        for e in events:
            key = (e["entity"], e["uid"], e["start"].time()) if e["repeats"] else id(e)
            groups.setdefault(key, []).append(e)
        said = []
        for group in list(groups.values())[:MAX_SAID]:
            if len(group) == 1:
                said.append(self.describe(group[0], name, with_day))
                continue
            days = [say_day(e["start"].date(), self.now().date(), short=True) for e in group[:MAX_SAID]]
            if len(group) > MAX_SAID:
                days.append(f"{len(group) - MAX_SAID} more days")
            said.append(f"{self.describe(group[0], name, False)} on {listing(days)}")
        if len(groups) > MAX_SAID:
            said.append(f"{len(groups) - MAX_SAID} more")
        head = label[:1].upper() + label[1:]
        return f"{head}: {listing(said)}."

    async def do_free(self, req):
        name, unknown = await self.resolve(req.who)
        if unknown:
            return "I couldn't tell who was speaking. Ask with a name."
        first, last, label = self.window(req)
        if label == "in the next seven days":   # no day said: today
            req.day = self.now().date()
            first, last, label = self.window(req)
        at = None
        if req.start:
            at = datetime.combine(req.day or first.date(), req.start, self.tz)
            stop = datetime.combine(at.date(), req.end, self.tz) if req.end else at + timedelta(hours=1)
            first, last = at, stop
            label = f"{say_day(at.date(), self.now().date())} at {say_time(req.start)}"
        events = await self.events(self.calendars(req.who, name), first, last)
        busy = [e for e in events if not e["all_day"] and e["start"] < last and e["end"] > first]
        whole = [e for e in events if e["all_day"]]
        asked = self.person(await self.hub.speaker())
        if req.who == "me" or (name and name == asked):
            free, busy_word = "You're free", "You're not free"
        elif name:
            free, busy_word = f"{name} is free", f"{name} is busy"
        else:
            free, busy_word = "You're both free", "Not both free"
        extra = ""
        if whole:
            extra = f" There is also {listing([self.owner(e['entity'], name) + e['title'] for e in whole[:3]])} all day."
        if not busy and whole:
            names = listing([self.owner(e["entity"], name) + e["title"] for e in whole[:3]])
            return f"Nothing at a set time {label}, but {names} {'is' if len(whole) == 1 else 'are'} on all day."
        if not busy:
            return f"{free} {label}, as far as the calendar says."
        said = [f"{self.owner(e['entity'], name)}{e['title']} from {say_time(e['start'].time())} to "
                f"{say_time(e['end'].time())}" + ("" if at or req.day else f" {say_day(e['start'].date(), self.now().date())}")
                for e in busy[:MAX_SAID]]
        return f"{busy_word} {label}: {listing(said)}.{extra}"

    async def search(self, req, name):
        """Upcoming events whose name holds the words asked for, soonest first."""
        now = self.now()
        first, last = now, now + timedelta(days=400)
        if req.day:
            first, last = self.midnight(req.day), self.midnight(req.day + timedelta(1))
        skip = {"the", "a", "an", "my", "our", "with", "at", "to", "of", "on", "s"}
        want = [t for t in re.split(r"\W+", req.title.lower()) if t and t not in skip]
        events = await self.events(self.calendars(req.who, name), first, last)
        if req.start:
            events = [e for e in events if e["start"].time() == req.start]
        if not want:
            return events if (req.day or req.start) else []
        return [e for e in events if all(t in re.split(r"\W+", e["title"].lower()) for t in want)]

    async def do_when(self, req):
        if not req.title:
            return "When is what? Say the name of the event."
        name, _ = await self.resolve(req.who)
        found = await self.search(req, name)
        if not found:
            return f"I can't find {req.title} in the calendar."
        e = found[0]
        out = self.describe(e, name, True)
        return f"{out[:1].upper() + out[1:]}{', and it repeats' if e['repeats'] else ''}."

    async def do_remove(self, req):
        name, _ = await self.resolve(req.who)
        if not req.title and not req.day and not req.start:
            if not self.last_added:
                return "Say which event, by its name or day."
            entity, summary, first, last = self.last_added
            found = [e for e in await self.events([entity], first, last)
                     if (MARK if e["important"] else "") + e["title"] == summary]
        else:
            found = await self.search(req, name)
        if not found:
            return f"I can't find {req.title or 'that'} in the calendar. Nothing was removed."
        e = found[0]
        different = {(x["entity"], x["uid"]) for x in found}
        if len(different) > 1 and not req.day:
            said = [self.describe(x, name, True) for x in found[:3]]
            return f"I found more than one: {listing(said)}. Say which day. Nothing was removed."
        if len(different) > 1:
            said = [self.describe(x, name, True) for x in found[:3]]
            return f"I found more than one: {listing(said)}. Say the name or the time. Nothing was removed."
        # a day was said: only that one time. No day: the whole series.
        one_time = bool(req.day) and e["repeats"]
        self.pending = (clock.monotonic() + PENDING_S, e["entity"], e["uid"], e["rid"] if one_time else None,
                        e["title"])
        what = self.describe(e, name, True)
        if e["repeats"]:
            what = f"only {what}" if one_time else f"every {e['title']} in the series, the next one {what}"
        return f"Remove {what}? Say: Allegra, yes remove it."

    async def do_confirm(self, req):
        pending, self.pending = self.pending, None
        if not pending or clock.monotonic() > pending[0]:
            return "There is nothing waiting to be removed."
        _, entity, uid, rid, title = pending
        await self.hub.delete(entity, uid, rid)
        self.last_added = None
        return f"Removed {title}."

    async def do_unknown(self, req):
        return "I didn't understand that about the calendar."


class Hub:
    """Home Assistant through the Supervisor proxy: one websocket for events and writes, REST for reads."""

    def __init__(self, session, token, base, ws_url):
        self.session, self.base, self.ws_url, self.token = session, base.rstrip("/"), ws_url, token
        self.headers = {"Authorization": f"Bearer {token}"}
        self.ws, self.msg_id, self.pending, self.sub = None, 0, {}, None
        self.queue = asyncio.Queue()

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30)
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_required":
            raise ConnectionError("unexpected greeting")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")
        self.pending = {}

    async def read(self):
        """Runs until the connection closes."""
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                for item in data if isinstance(data, list) else [data]:
                    if item.get("type") == "result" and item.get("id") in self.pending:
                        self.pending.pop(item["id"]).set_result(item)
                    elif item.get("type") == "event" and item.get("id") == self.sub:
                        self.queue.put_nowait((item.get("event") or {}).get("data") or {})
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed"))

    async def command(self, ctype, **fields):
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, 10)
        if not res.get("success"):
            raise RuntimeError(f"{ctype}: {(res.get('error') or {}).get('message')}")
        return res.get("result")

    async def subscribe(self):
        self.sub = self.msg_id + 1
        await self.command("subscribe_events", event_type=EVENT)

    async def get(self, path, **params):
        async with self.session.get(f"{self.base}/{path}", headers=self.headers, params=params) as r:
            r.raise_for_status()
            return await r.json()

    async def events(self, entity, start, end):
        return await self.get(f"calendars/{quote(entity)}", start=start.isoformat(), end=end.isoformat())

    async def create(self, entity, event):
        await self.command("calendar/event/create", entity_id=entity, event=event)

    async def delete(self, entity, uid, rid):
        extra = {"recurrence_id": rid} if rid else {}
        await self.command("calendar/event/delete", entity_id=entity, uid=uid, **extra)

    async def speaker(self):
        try:
            state = await self.get(f"states/{SPEAKER}")
            age = datetime.now().astimezone() - datetime.fromisoformat(state.get("last_reported") or state["last_updated"])
            return state["state"] if age.total_seconds() <= SPEAKER_S else ""
        except (aiohttp.ClientError, KeyError, ValueError):
            return ""

    async def publish(self, request_id, speech):
        attrs = {"friendly_name": "Allegra calendar answer", "icon": "mdi:calendar", "speech": speech}
        async with self.session.post(f"{self.base}/states/{SENSOR}", headers=self.headers,
                                     json={"state": request_id, "attributes": attrs}) as r:
            r.raise_for_status()


def parse_people(value):
    """'Alex=calendar.alex, Sam=calendar.sam' -> {"Alex": "calendar.alex", ...}"""
    out = {}
    for part in value.split(","):
        name, _, entity = part.partition("=")
        if name.strip() and entity.strip().startswith("calendar."):
            out[name.strip()] = entity.strip()
    return out


async def handle(calendar, hub, data):
    request_id, text = str(data.get("id") or ""), str(data.get("text") or "")[:500]
    if not request_id or not text:
        return
    started = clock.monotonic()
    try:
        speech = await calendar.answer(text)
    except Exception as e:     # say that it failed, never invent an answer; the words stay out of the log
        log.warning("Calendar request failed: %s", type(e).__name__)
        speech = "The calendar didn't work just now."
    try:
        await hub.publish(request_id, speech)
    except aiohttp.ClientError as e:
        log.warning("Could not set %s: %s", SENSOR, type(e).__name__)
    log.info("Request answered in %d ms", (clock.monotonic() - started) * 1000)


async def run(session, token, base, ws_url, people, shared):
    hub = Hub(session, token, base, ws_url)
    await hub.connect()
    reader = asyncio.create_task(hub.read())
    try:
        tz = ZoneInfo((await hub.command("get_config"))["time_zone"])
        calendar = Calendar(hub, people, shared, tz)
        await hub.subscribe()
        log.info("Ready: %d calendars", len(people) + 1)
        while True:
            getter = asyncio.create_task(hub.queue.get())
            done, _ = await asyncio.wait({getter, reader}, return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                raise ConnectionError("connection closed")
            await handle(calendar, hub, getter.result())
    finally:
        reader.cancel()
        await hub.ws.close()


async def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ["SUPERVISOR_TOKEN"]
    base = os.environ.get("HA_API", "http://supervisor/core/api")
    ws_url = os.environ.get("HA_WS", "ws://supervisor/core/websocket")
    people = parse_people(os.environ.get("PEOPLE", ""))
    shared = os.environ.get("SHARED", "calendar.home_shared")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        while True:
            try:
                await run(session, token, base, ws_url, people, shared)
            except Exception as e:
                log.warning("Lost Home Assistant (%s); trying again in 10 s", type(e).__name__)
            await asyncio.sleep(10)


if __name__ == "__main__":
    asyncio.run(main())
