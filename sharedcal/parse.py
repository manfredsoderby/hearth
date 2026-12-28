"""Turns one spoken or typed calendar sentence into a Request. No network, no model: plain rules.

The sentence is split into words. Each word keeps what was said (for the event's name) and a plain form used for
matching ("twenty first" -> "21st"). Every part that is understood (date, time, length, repeat, calendar) is marked
as used; what is left over is the event's name.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_ORD = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
        "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
        "twentieth"]
WD = "(?:" + "|".join(WEEKDAYS) + ")"
MON = "(?:" + "|".join(MONTHS) + ")"


@dataclass
class Request:
    kind: str                      # add, query, free, when, remove, confirm, unknown
    title: str = ""
    who: str = ""                  # a person's name, "me", "both", or "" (not said)
    day: date | None = None
    end_day: date | None = None    # last day, when a span of days was said
    start: time | None = None
    end: time | None = None
    minutes: int | None = None
    rrule: str = ""
    repeat: str = ""               # the repeat in words
    important: bool = False
    span: str = ""                 # "week", "next week", "weekend", "month", "next month", "next" for queries
    problem: str = ""              # why it cannot be done, as a sentence to say


class Words:
    def __init__(self, text):
        text = re.sub(r"\b([ap])\s*\.\s*m\b\.?", r"\1m", text.replace("’", "'"), flags=re.I)
        text = re.sub(r"(?<=\d)\.(?=\d\d\b)", ":", text)
        text = re.sub(r"(?<=\d)\s*-\s*(?=\d)", " to ", text)
        raw = [w for w in re.split(r"[\s,;!?\"()]+|\.(?!\d)", text) if w and w != "-"]
        # "a m" after a number (the speech engine drops the dots)
        merged = []
        for w in raw:
            if w.lower() == "m" and merged and merged[-1].lower() in ("a", "p") and len(merged) > 1 \
                    and re.search(r"\d|^(?:" + "|".join(_ONES) + ")$", merged[-2], re.I):
                merged[-1] += "m"
            else:
                merged.append(w)
        self.said, self.plain = [], []
        i = 0
        while i < len(merged):
            low = merged[i].lower()
            nxt = merged[i + 1].lower() if i + 1 < len(merged) else ""
            parts = low.split("-")
            if len(parts) == 2 and parts[0] in _TENS:
                low, nxt_join = parts[0], parts[1]
            else:
                nxt_join = None
            unit = nxt_join or nxt
            take = 1
            if low in _TENS and unit in _ONES[1:10]:
                plain, take = str(_TENS[low] + _ONES.index(unit)), 1 if nxt_join else 2
            elif low in _TENS and unit in _ORD[:9]:
                plain, take = _suffix(_TENS[low] + _ORD.index(unit) + 1), 1 if nxt_join else 2
            elif low in _TENS:
                plain = str(_TENS[low])
            elif low == "thirtieth":
                plain = "30th"
            elif low in _ONES:
                plain = str(_ONES.index(low))
            elif low in _ORD:
                plain = _suffix(_ORD.index(low) + 1)
            else:
                plain = merged[i].lower()
            self.said.append(" ".join(merged[i:i + take]))
            self.plain.append(plain)
            i += take
        self.used = [False] * len(self.plain)

    def find(self, pattern, use=True):
        """First match of pattern over the unused words (whole words only). Marks them used."""
        text, starts = "", []
        for i, w in enumerate(self.plain):
            starts.append(len(text))
            text += ("\x00" if self.used[i] else w) + " "
        m = re.search(r"(?<!\S)(?:" + pattern + r")(?!\S)", text)
        if m and use:
            for i, s in enumerate(starts):
                if m.start() <= s < m.end():
                    self.used[i] = True
        return m

    def rest(self):
        return [s for s, u in zip(self.said, self.used) if not u]


def _suffix(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


# ---- dates ---------------------------------------------------------------------------------------------------------

def _safe_date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _upcoming(month, day, year, today):
    if year:
        return _safe_date(year, month, day)
    for y in (today.year, today.year + 1, today.year + 4):
        d = _safe_date(y, month, day)
        if d and d >= today:
            return d
    return None


HOLIDAYS = {"christmas eve": (12, 24), "christmas day": (12, 25), "boxing day": (12, 26), "new year's eve": (12, 31),
            "new year's day": (1, 1), "valentine's day": (2, 14), "midsummer eve": (6, 19)}
PARTS = {"morning": 9, "afternoon": 14, "evening": 19, "night": 21}


def find_day(w, today):
    """The next date said in the words, or None."""
    lead = r"(?:(?:on|for|at) )?"
    names = "(" + "|".join(HOLIDAYS) + ")"
    # a holiday is a date after "on", or right after "... to the calendar"; elsewhere it is part of the event's name
    m = w.find("on " + names) or w.find("(?<=\x00 )" + names)
    if m:
        month, day = HOLIDAYS[m.group(1)]
        if m.group(1) == "midsummer eve":      # the Friday between 19 and 25 June
            for year in (today.year, today.year + 1):
                d = date(year, 6, 19)
                d += timedelta((4 - d.weekday()) % 7)
                if d >= today:
                    return d
        return _upcoming(month, day, 0, today)
    if w.find(lead + "(?:the )?day after tomorrow"):
        return today + timedelta(2)
    m = w.find(lead + r"(today|tonight|tomorrow)(?:'s)?")
    if m:
        return today + timedelta(1 if m.group(1) == "tomorrow" else 0)
    if w.find(r"this (?=morning|afternoon|evening)"):
        return today
    m = w.find(lead + rf"(?:the )?(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({MON})(?: (20\d\d))?")
    if m:
        return _upcoming(MONTHS.index(m.group(2)) + 1, int(m.group(1)), int(m.group(3) or 0), today)
    m = w.find(lead + rf"({MON}) (?:the )?(\d{{1,2}})(?:st|nd|rd|th)?(?: (20\d\d))?")
    if m:
        return _upcoming(MONTHS.index(m.group(1)) + 1, int(m.group(2)), int(m.group(3) or 0), today)
    m = w.find(lead + rf"(?:(next|this|this coming|coming) )?({WD})(?:'s)?(?: the (\d{{1,2}})(?:st|nd|rd|th))?")
    if m:
        ahead = (WEEKDAYS.index(m.group(2)) - today.weekday()) % 7
        if ahead == 0 and not (m.group(1) or "").startswith("this"):
            ahead = 7
        d = today + timedelta(ahead)
        if m.group(3) and d.day != int(m.group(3)):   # "Friday the 15th": the number is the clearer of the two
            d = _day_of_month(int(m.group(3)), today) or d
        return d
    m = w.find(lead + r"the (\d{1,2})(?:st|nd|rd|th)")
    if m:
        return _day_of_month(int(m.group(1)), today)
    m = w.find(r"in (\d+|a|an) (day|week)s?(?: time)?")
    if m:
        n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
        return today + timedelta(n * (7 if m.group(2) == "week" else 1)) if n <= 1000 else None
    return None


def _day_of_month(day, today):
    year, month = today.year, today.month
    for _ in range(13):
        d = _safe_date(year, month, day)
        if d and d >= today:
            return d
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


# ---- times ---------------------------------------------------------------------------------------------------------

T = (r"(?:(?:half|quarter) (?:past|to) \d{1,2}(?: ?(?:am|pm))?|half \d{1,2}(?: ?(?:am|pm))?|noon|midday|midnight|"
     r"\d{1,2}:\d\d(?: ?(?:am|pm))?|\d{3,4}(?: ?(?:am|pm))?|"
     r"\d{1,2}(?: (?:[0-5]\d))?(?: ?(?:am|pm)| o'?clock(?: (?:am|pm))?)?)")


def _clock(text, part=""):
    """'half past 3', '1626', '3 30 pm' -> (hour, minute, said_which_half). None if it is no time."""
    if re.match(r"0\d", text):              # "07:15" is written the 24 hour way
        part = part or "am"
    half = "pm" if re.search(r"pm\b", text) else "am" if re.search(r"am\b", text) else ""
    text = re.sub(r"\s*(?:o'?clock|am\b|pm\b)", "", text).strip()
    if text in ("noon", "midday"):
        return 12, 0, "pm"
    if text == "midnight":
        return 0, 0, "am"
    m = re.fullmatch(r"(half|quarter) (past|to) (\d+)", text)
    if m:
        hour, minute = int(m.group(3)), 30 if m.group(1) == "half" else 15
        if m.group(2) == "to":
            hour, minute = hour - 1 or 12, 60 - minute
    elif text.startswith("half "):          # British "half three" = 3:30
        hour, minute = int(text[5:]), 30
    elif re.fullmatch(r"\d{3,4}", text):
        hour, minute = int(text[:-2]), int(text[-2:])
    else:
        bits = [int(x) for x in re.split(r"[ :]", text)]
        hour, minute = bits[0], bits[1] if len(bits) > 1 else 0
    if hour > 23 or minute > 59 or (half and hour > 12):
        return None
    half = half or part
    if half == "pm" and hour < 12:
        hour += 12
    elif half == "am" and hour == 12:
        hour = 0
    elif not half and 1 <= hour <= 7:       # a calendar entry "at 3" means the afternoon
        hour += 12
    return hour, minute, half


def day_part(w):
    """"morning", "afternoon", "evening", "night" or "", read before anything is marked as used."""
    m = w.find(r"(?:in the|this|at|today|tomorrow|" + WD + r") (morning|afternoon|evening|night)|(tonight)", use=False)
    return (m.group(1) or "evening") if m else ""


def find_times(w, spoken_part=""):
    """(start, end) as time objects; either may be None."""
    part = "" if not spoken_part else "am" if spoken_part == "morning" else "pm"
    start = end = None
    m = w.find(rf"(?:from|between) ({T}) (?:to|until|till|and) ({T})")
    if not m:
        m = w.find(rf"(?:at )?({T}) (?:to|until|till) ({T})")
    if m:
        a, b = _clock(m.group(1), part), _clock(m.group(2), part)
        if a and b:
            start, end = time(a[0], a[1]), time(b[0], b[1])
            if end <= start and b[0] + 12 < 24 and not b[2]:
                end = time(b[0] + 12, b[1])
            # "from 2 to 3 pm": the first one shares the afternoon
            if not a[2] and b[2] == "pm" and start.hour + 12 <= end.hour and start.hour < 12:
                start = time(start.hour + 12, start.minute)
    if not start:
        m = w.find(rf"(?:at|from) ({T})") or w.find(r"(\d{1,2}(?::\d\d)? ?(?:am|pm)|\d{1,2}:\d\d|noon|midday|"
                                                   r"(?:half|quarter) (?:past|to) \d{1,2}|\d{1,2} o'?clock)")
        c = m and _clock(m.group(1), part)
        if c:
            start = time(c[0], c[1])
    if start and not end:
        m = w.find(rf"(?:until|till) ({T})")
        c = m and _clock(m.group(1), part)
        if c:
            end = time(c[0], c[1])
    if spoken_part:
        w.find(r"(?:in the |this |at )?" + spoken_part)
    return start, end


def find_length(w):
    """Minutes, from 'for 2 hours' and the like."""
    if w.find(r"for (?:an|1) hour and a half|for 1 and a half hours"):
        return 90
    if w.find(r"for half an hour"):
        return 30
    m = w.find(r"for (\d+|an|a) (hour|minute|min)s?(?: and a half)?")
    if not m:
        return None
    n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
    return min(n * (60 if m.group(2) == "hour" else 1), 24 * 60) or None


def find_repeat(w, today):
    """(rrule, words, day) for 'every week', 'every other Tuesday', 'yearly' and so on."""
    m = w.find(r"(?:on )?the (\d{1,2})(?:st|nd|rd|th) (?:of )?(?:every|each) month")
    if m:
        return "FREQ=MONTHLY", "every month", _day_of_month(int(m.group(1)), today)
    if w.find(r"(?:on )?(?:every weekday|every work ?day|on weekdays)"):
        day = today + timedelta(max(0, 7 - today.weekday()) if today.weekday() > 4 else 0)
        return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "every weekday", day
    m = w.find(rf"(?:on )?every (other |second |2nd |\d+ )?({WD}|day|week|month|year)s?")
    if m:
        step = (m.group(1) or "").strip()
        n = 2 if step in ("other", "second", "2nd") else int(step) if step else 1
        unit = m.group(2)
        day = None
        if unit in WEEKDAYS:
            day = today + timedelta((WEEKDAYS.index(unit) - today.weekday()) % 7)
            freq, words = "WEEKLY", unit.title()
        else:
            freq = {"day": "DAILY", "week": "WEEKLY", "month": "MONTHLY", "year": "YEARLY"}[unit]
            words = unit
        rule = f"FREQ={freq}" + (f";INTERVAL={n}" if n > 1 else "")
        return rule, ("every other " if n == 2 else f"every {n} " if n > 2 else "every ") + words + ("s" if n > 2 else ""), day
    m = w.find(r"daily|weekly|monthly|yearly|annually|(?:once )?(?:a|every) fortnight|fortnightly")
    if m:
        word = m.group(0)
        if "fortnight" in word:
            return "FREQ=WEEKLY;INTERVAL=2", "every other week", None
        freq = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY"}.get(word, "YEARLY")
        return f"FREQ={freq}", {"DAILY": "every day", "WEEKLY": "every week", "MONTHLY": "every month",
                                "YEARLY": "every year"}[freq], None
    return "", "", None


# ---- the whole sentence --------------------------------------------------------------------------------------------

def _who(w, people):
    """Which calendar was named: a person, "me", "both" or ""."""
    names = "|".join(re.escape(p.lower()) for p in people) or "(?!)"
    lead = r"(?:(?:to|on|in|into|from) )?"
    m = w.find(lead + rf"(my|our|the|{names})(?:'s|s)? (?:(?:shared|home|joint|family) )?calendar")
    if not m:
        m = w.find(lead + r"(?:(my|our|the) )?(?:(?:shared|home|joint|family) )?calendar")
    if m:
        word = m.group(1)
        if word == "my":
            return "me"
        if word in (None, "the"):
            return ""
        return "both" if word == "our" else next(p for p in people if p.lower() == word)
    return ""


def parse(text, now: datetime, people=()):
    """text as heard or typed -> Request. now is the hub's local time."""
    w = Words(text)
    today = now.date()
    names = "|".join(re.escape(p.lower()) for p in people) or "(?!)"
    w.find(r"(?:hey )?(?:allegra|leggy)")
    if w.find(r"(?:yes )(?:please )?(?:remove|delete|cancel) (?:it|that)(?: please)?"):
        return Request("confirm")

    w.find(r"(?:(?:could|can|would|will) you(?: please)?|please|you|i(?:'d| would) like to|i want to|let's)")

    if w.find(r"(?:add|put|enter|save|create|schedule)", use=False) and w.plain and \
            w.find(r"(?:add|put|enter|save|create|schedule)(?: in)?"):
        return _parse_add(w, now, people, names)

    if w.find(r"(?:remove|delete|cancel|take)"):
        r = Request("remove", who=_who(w, people))
        w.find(r"off|from|out of")
        r.day = find_day(w, today)
        r.start, _ = find_times(w)
        r.title = _title(w.rest(), drop_first=("the", "my", "our", "that", "this", "event", "appointment"))
        if r.title.lower() in ("it", "that", "the last one", "last one", ""):
            r.title = ""
        return r

    if w.find(r"when (?:is|are|am|do|does|did)|when's", use=True):
        r = Request("when", who=_who(w, people))
        w.find(r"on|in")
        r.title = _title(w.rest(), drop_first=("the", "my", "our", "i", "we", "have", "a", "an", "next"),
                         drop_last=("on", "scheduled", "planned", "again"))
        return r

    free = w.find(rf"(?:am (i)|are (we)|is ({names}))(?: (?:both|all))? (?:free|busy|available|doing anything)")
    r = Request("free" if free else "query")
    subject = free or w.find(rf"(?:do (i|we)|does ({names})) have (?:anything|something|plans)"
                             rf"(?: (?:planned|booked))?|(?:do (i|we)|does ({names})) have")
    if subject:
        word = next(g for g in subject.groups() if g)
        r.who = "me" if word == "i" else "both" if word == "we" else next(p for p in people if p.lower() == word)
    named = _who(w, people)
    r.who = named or r.who
    r.rrule, r.repeat, _ = "", "", None
    m = w.find(r"(?:for |during |in )?(?:(this|next) (week|weekend|month)|(?:at|on) the weekend)")
    if m:
        unit = m.group(2) or "weekend"
        r.span = ("next " if m.group(1) == "next" else "") + unit
    else:
        r.day = find_day(w, today)
    r.start, r.end = find_times(w)
    if not free:
        if w.find(r"my (?:plans|schedule)"):
            r.who = r.who or "me"
        elif w.find(r"our (?:plans|schedule)"):
            r.who = r.who or "both"
        m = w.find(rf"(?:for )?({names})(?:'s)? (?:plans|schedule)")
        if m:
            r.who = next(p for p in people if p.lower() == m.group(1))
        if w.find(r"(?:what|what's)(?: is)? (?:the )?next(?: thing)?|next (?:event|appointment|thing)", use=False):
            r.span = r.span or "next"
    return r


def _title(words, drop_first=(), drop_last=()):
    words = list(words)
    while words and words[0].lower() in drop_first:
        words.pop(0)
    while words and words[-1].lower() in drop_last:
        words.pop()
    title = " ".join(words).strip(" :-")
    return title[:1].upper() + title[1:]


def _parse_add(w, now, people, names):
    today = now.date()
    r = Request("add", who=_who(w, people))
    w.find(r"(?:a |an )?(?:new )?(?:calendar )?(?:event|entry)(?: (?:called|named|for))?")
    r.important = bool(w.find(r"(?:and )?(?:mark (?:it )?(?:as )?)?(?:it's |its |it is )?(?:very )?important"))
    r.rrule, r.repeat, repeat_day = find_repeat(w, today)

    # a span of days: "from Friday to Sunday", "3rd May until 7th May"
    m = w.find(rf"(?:from )?({WD}|tomorrow|today|(?:the )?\d{{1,2}}(?:st|nd|rd|th)(?: (?:of )?{MON})?|{MON} \d{{1,2}}"
               rf"(?:st|nd|rd|th)?) (?:to|until|till|through) ((?:the )?{WD}|(?:the )?\d{{1,2}}(?:st|nd|rd|th)"
               rf"(?: (?:of )?{MON})?|{MON} \d{{1,2}}(?:st|nd|rd|th)?)")
    if m:
        a, b = (x if x.startswith(("the ", *WEEKDAYS, *MONTHS, "to")) else "the " + x for x in m.groups())
        if re.fullmatch(r"the \d+\w\w", a):      # "3rd to 5th of May": the month is said once
            month = re.search(MON, b)
            a += f" {month.group(0)}" if month else ""
        elif re.fullmatch(r"the \d+\w\w", b) and re.search(MON, a):
            b += f" {re.search(MON, a).group(0)}"
        r.day = find_day(Words(a), today)
        r.end_day = find_day(Words(b), r.day or today)
    else:
        all_day = bool(w.find(r"(?:for )?(?:the )?(?:all|whole|entire) day(?: long)?"))
        part = day_part(w)
        said_day = find_day(w, today)
        r.day = said_day or repeat_day
        r.minutes = find_length(w)
        r.start, r.end = find_times(w, part)
        if part and not r.start and r.day and not all_day:    # "tomorrow morning" with no clock time
            r.start = time(PARTS[part], 0)
        if all_day:
            r.start = r.end = None
        if not r.day and w.find(r"(?:this|next) (?:week|weekend|month)", use=False):
            r.problem = "Which day? Say it again with the day."
            return r
        if not said_day and repeat_day == today and r.start and datetime.combine(today, r.start) < now.replace(tzinfo=None):
            if "BYDAY" in r.rrule:          # every weekday: tomorrow, or Monday after a Friday
                r.day = today + timedelta(3 if today.weekday() == 4 else 1)
            else:
                r.day = today + timedelta(7)    # "every Monday" said on Monday night starts next week
        if not r.day and r.start:
            r.day = today if datetime.combine(today, r.start) > now.replace(tzinfo=None) else today + timedelta(1)

    m = w.find(r"for (?:me|myself)")
    if m:
        r.who = r.who or "me"
    elif w.find(r"for (?:us|both of us|the both of us|us both)"):
        r.who = r.who or "both"
    elif not r.who and not w.find(r"present|gift|surprise|party", use=False):
        m = w.find(rf"for ({names})", use=False)
        if m:
            r.who = next(p for p in people if p.lower() == m.group(1))

    r.title = _title(w.rest(), drop_first=("a", "an", "the", "that", "to", "in", "on", "into", "called", "and", ":"),
                     drop_last=("on", "at", "in", "to", "from", "and", "for", "the", "please", "starting"))
    if re.search(r"\bbirthday\b", r.title, re.I) and not r.rrule:
        r.rrule, r.repeat = "FREQ=YEARLY", "every year"
    if not r.title:
        r.problem = "What should I call it? Say it again with a name."
    elif not r.day:
        r.problem = f"Which day is {r.title}? Say it again with the day."
    elif r.end_day and r.end_day < r.day:
        r.problem = "Those days are in the wrong order. Say it again."
    return r
