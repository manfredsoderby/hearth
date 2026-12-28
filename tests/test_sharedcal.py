"""Calendar: the sentence rules and the answers, with a made-up hub. Run: python tests/test_sharedcal.py"""
import asyncio
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sharedcal"))
import app       # noqa: E402
import voice     # noqa: E402
from parse import parse  # noqa: E402

TZ = ZoneInfo("Europe/Stockholm")
NOW = datetime(2026, 12, 28, 19, 0, tzinfo=TZ)      # a Monday evening
PEOPLE = {"Alex": "calendar.alex", "Sam": "calendar.sam"}
bad = 0


def check(name, got, want):
    global bad
    if got != want:
        bad += 1
        print("FAIL", name, "\n   got ", got, "\n   want", want)


def p(text):
    return parse(text, NOW, tuple(PEOPLE))


def added(text):
    r = p(text)
    return (r.title, str(r.day), str(r.start)[:5] if r.start else "", r.rrule, r.who)


ADDS = {
    "Add dentist to the calendar on Friday at 3.": ("Dentist", "2027-01-01", "15:00", "", ""),
    "Can you put the vet for the cat on our calendar next Tuesday at half past ten":
        ("Vet for the cat", "2026-12-29", "10:30", "", "both"),
    "add dentist to the calendar on friday at three thirty": ("Dentist", "2027-01-01", "15:30", "", ""),
    "add dentist to the calendar on the 14th at quarter to five": ("Dentist", "2027-01-14", "16:45", "", ""),
    "add dentist to the calendar january fifth at 9 a m": ("Dentist", "2027-01-05", "09:00", "", ""),
    "add dentist to the calendar 5 january at 9.30": ("Dentist", "2027-01-05", "09:30", "", ""),
    "add gym to my calendar every Monday from 6 to 7 pm": ("Gym", "2027-01-04", "18:00", "FREQ=WEEKLY", "me"),
    "add choir to the calendar every other thursday at seven":
        ("Choir", "2026-12-31", "19:00", "FREQ=WEEKLY;INTERVAL=2", ""),
    "add rent to the calendar on the first of every month": ("Rent", "2027-01-01", "", "FREQ=MONTHLY", ""),
    "add standup to the calendar every weekday at 9":
        ("Standup", "2026-12-29", "09:00", "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", ""),
    "add Sam's birthday to the calendar on the fourteenth of March":
        ("Sam's birthday", "2027-03-14", "", "FREQ=YEARLY", ""),
    "add christmas eve dinner to the calendar on christmas eve":
        ("Christmas eve dinner", "2027-12-24", "", "", ""),
    "add concert to the calendar at 8 tonight": ("Concert", "2026-12-28", "20:00", "", ""),
    "add swim to the calendar tomorrow morning": ("Swim", "2026-12-29", "09:00", "", ""),
    "add flight to the calendar on the twenty third of june from 07:15 to 11:40":
        ("Flight", "2027-06-23", "07:15", "", ""),
    "add to the calendar dentist on friday": ("Dentist", "2027-01-01", "", "", ""),
    "put call mum in the calendar at 5": ("Call mum", "2026-12-29", "17:00", "", ""),
    "add dentist for Sam to the calendar on friday": ("Dentist for Sam", "2027-01-01", "", "", "Sam"),
    "add a present for Sam to the calendar on friday": ("Present for Sam", "2027-01-01", "", "", ""),
}
for text, want in ADDS.items():
    check(text, added(text), want)

r = p("add conference to the calendar 3rd to 5th of may")
check("span", (str(r.day), str(r.end_day)), ("2027-05-03", "2027-05-05"))
check("no day", bool(p("add something to the calendar").problem), True)
check("next week is not a day", bool(p("add dentist to the calendar next week").problem), True)
check("no name", bool(p("add to the calendar on friday").problem), True)
check("confirm", p("yes remove it").kind, "confirm")
check("confirm, politely", p("yes please delete it").kind, "confirm")
check("in the calendar add", added("In the calendar add a haircut on Friday at 2"), ("Haircut", "2027-01-01", "14:00", "", ""))
check("have anything is a question", (p("do we have anything planned next month").kind,
                                     p("do we have anything planned next month").span), ("query", "next month"))


class Hub:
    """Calendars in memory, shaped like Home Assistant's calendar API. Repeats are not expanded."""

    def __init__(self):
        self.store, self.who, self.n = {}, "unknown", 0

    async def events(self, entity, start, end):
        def moment(v):
            return datetime.fromisoformat(v["dateTime"]) if "dateTime" in v \
                else datetime.combine(date.fromisoformat(v["date"]), time(0), TZ)
        return [e for e in self.store.get(entity, []) if moment(e["start"]) < end and moment(e["end"]) > start]

    async def create(self, entity, event):
        self.n += 1
        key = "dateTime" if "T" in event["dtstart"] else "date"
        self.store.setdefault(entity, []).append(
            {"summary": event["summary"], "start": {key: event["dtstart"]}, "end": {key: event["dtend"]},
             "uid": f"u{self.n}", "rrule": event.get("rrule")})

    async def delete(self, entity, uid, rid):
        self.store[entity] = [e for e in self.store[entity] if e["uid"] != uid]

    async def speaker(self):
        return self.who


async def talk():
    hub = Hub()
    cal = app.Calendar(hub, PEOPLE, "calendar.home", TZ, now=lambda: NOW)
    say = cal.answer
    hub.who = "alex"
    check("add", await say("add dentist to the calendar on friday at 3"),
          "Added Dentist, Friday the 1st of January, at 3 in the afternoon, to the shared calendar.")
    check("add mine", await say("add important tax call to my calendar tomorrow at 1400 for two hours"),
          "Added Tax call, tomorrow, Tuesday the 29th, from 2 in the afternoon to 4 in the afternoon, "
          "to Alex's calendar. Marked important.")
    check("important is marked", hub.store["calendar.alex"][0]["summary"], app.MARK + "Tax call")
    check("clash", "Note that Dentist is at the same time." in await say("add lunch to the calendar friday at 3"), True)
    hub.who = "unknown"
    check("unknown speaker", await say("add swim to my calendar on friday at 8"),
          "I couldn't tell who was speaking. Added Swim, Friday the 1st of January, at 8 in the morning, "
          "to the shared calendar.")
    hub.who = "Sam"
    check("others are named", await say("what's on the calendar tomorrow"),
          "Tomorrow, Tuesday the 29th: Alex's Tax call at 2 in the afternoon.")
    check("free, other", await say("is Alex free tomorrow at 3"),
          "Alex is busy tomorrow, Tuesday the 29th at 3 in the afternoon: Tax call from 2 in the afternoon "
          "to 4 in the afternoon.")
    check("free, self", await say("am I free on Sunday"),
          "You're free Sunday the 3rd of January, as far as the calendar says.")
    check("when", await say("when is the dentist on the calendar"),
          "Dentist Friday the 1st of January at 3 in the afternoon.")
    check("asks first", await say("remove the dentist from the calendar"),
          "Remove Dentist Friday the 1st of January at 3 in the afternoon? Say: Allegra, yes remove it.")
    check("removed", await say("yes remove it"), "Removed Dentist.")
    check("only once", await say("yes remove it"), "There is nothing waiting to be removed.")
    await say("add dinner to the calendar on friday at 7 pm")
    await say("remove that from the calendar")
    await say("what's on the calendar")
    check("another request drops the question", await say("yes remove it"), "There is nothing waiting to be removed.")
    check("no match", await say("delete the opera from the calendar"),
          "I can't find Opera in the calendar. Nothing was removed.")
    check("two match", "Say which day. Nothing was removed." in await say("remove lunch from the calendar")
          if await say("add lunch to the calendar on saturday at 12") else False, True)


async def repeats():
    hub = Hub()

    async def events(entity, start, end):
        if entity != "calendar.home":
            return []
        return [{"summary": "Standup", "uid": "s", "recurrence_id": str(n), "rrule": "FREQ=DAILY",
                 "start": {"dateTime": f"2027-01-0{n}T09:00:00+01:00"},
                 "end": {"dateTime": f"2027-01-0{n}T10:00:00+01:00"}} for n in (4, 5)]
    hub.events = events
    cal = app.Calendar(hub, PEOPLE, "calendar.home", TZ, now=lambda: NOW)
    check("repeats said once", await cal.answer("what's on the calendar next week"),
          "Next week: Standup at 9 in the morning on Monday the 4th of January and Tuesday the 5th of January.")


asyncio.run(talk())
asyncio.run(repeats())

auto = voice.automation(["Alex", "Sam"])
check("add needs the word calendar", all("calendar" in s for s in auto["triggers"][0]["command"] if "add|put" in s), True)

print("all calendar tests pass" if not bad else f"{bad} failed")
sys.exit(1 if bad else 0)
