"""Turns written text into what Vera should say: numbers, times, money, temperatures and units as words,
and markdown, emoji and stray symbols removed. Pocket TTS reads raw text with no normaliser of its own
(tested 29 Nov 2026: "-3°C" lost its minus sign, "€45.50" came out as "45 days"), so this runs on every
sentence, whether it came from Claude or from Home Assistant's own replies."""

import re

from num2words import num2words


# The line Claude gives when what it was handed made no sense (room talk, a cut-off word, a wake with nothing after it).
UNHEARD = re.compile(r"i (didn['\u2019]?t|did not) (quite )?(catch|get|understand) (that|what you said)[.!?]?", re.IGNORECASE)


def unheard(sentence: str) -> bool:
    return bool(UNHEARD.fullmatch(sentence.strip()))


def words(n) -> str:
    return num2words(n, lang="en").replace(",", "")


def number(text: str) -> str:
    """A written number ("1,250", "3.5", "-2") as words."""
    neg = text.startswith(("-", "−"))
    text = text.lstrip("-−").replace(",", "")
    if "." in text:
        whole, frac = text.split(".", 1)
        spoken = f"{words(int(whole or 0))} point {' '.join(words(int(d)) for d in frac)}"
    else:
        spoken = words(int(text))
    return ("minus " if neg else "") + spoken


NUM = r"[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-−]?\d+(?:\.\d+)?"

CURRENCY_BEFORE = {"€": ("euro", "euros", "cent", "cents"), "$": ("dollar", "dollars", "cent", "cents"),
                   "£": ("pound", "pounds", "pence", "pence")}
CURRENCY_AFTER = {"kr": ("krona", "kronor", "öre", "öre"), "sek": ("krona", "kronor", "öre", "öre"),
                  "eur": ("euro", "euros", "cent", "cents"), "euro": ("euro", "euros", "cent", "cents"),
                  "euros": ("euro", "euros", "cent", "cents"), "usd": ("dollar", "dollars", "cent", "cents"),
                  "gbp": ("pound", "pounds", "pence", "pence")}

UNITS = {"km/h": "kilometres per hour", "kph": "kilometres per hour", "mph": "miles per hour",
         "km": "kilometres", "kg": "kilos", "cm": "centimetres", "mm": "millimetres", "kwh": "kilowatt hours",
         "ml": "millilitres", "min": "minutes", "mins": "minutes", "h": "hours", "hrs": "hours", "%": "percent"}


def money(amount: str, names) -> str:
    one, many, sub_one, sub_many = names
    amount = amount.replace(",", "")
    whole, _, frac = amount.partition(".")
    w = int(whole)
    spoken = f"{words(w)} {one if w == 1 else many}"
    if frac and int(frac[:2].ljust(2, "0")):
        c = int(frac[:2].ljust(2, "0"))
        spoken += f" {words(c)}"  # "forty-five euros fifty", the way people say it
    return spoken


def clock(h: int, m: int) -> str:
    if h > 12:                       # 24-hour times stay 24-hour: "twenty thirty"
        return f"{words(h)} {'hundred' if m == 0 else ('oh ' + words(m) if m < 10 else words(m))}"
    hour = words(h if h else 12)
    nxt = words(h % 12 + 1)
    if m == 0:
        return f"{hour} o'clock"
    if m == 15:
        return f"quarter past {hour}"
    if m == 30:
        return f"half past {hour}"
    if m == 45:
        return f"quarter to {nxt}"
    return f"{hour} oh {words(m)}" if m < 10 else f"{hour} {words(m)}"


EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def normalize(text: str) -> str:
    t = text
    # markdown and decoration
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)            # [text](link) -> text
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"(?m)^\s*(?:[-*•]|\d+\.)\s+", "", t)           # list bullets
    t = re.sub(r"[*_`#>|~]+", "", t)
    t = EMOJI.sub("", t)
    # temperatures: -3°C, -3.2 °C, 20 °F
    t = re.sub(rf"({NUM})\s?°\s?([CF])?\b", lambda m: number(m.group(1)) + (" degrees Fahrenheit" if m.group(2) == "F" else " degrees"), t)
    # money: €45.50, $20, £15.99, 45 kr, 120 SEK
    t = re.sub(r"([€$£])\s?(\d[\d,]*(?:\.\d+)?)", lambda m: money(m.group(2), CURRENCY_BEFORE[m.group(1)]), t)
    t = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s?(kr|sek|eur|euros?|usd|gbp)\b", lambda m: money(m.group(1), CURRENCY_AFTER[m.group(2).lower()]), t, flags=re.I)
    # clock times: 8:10, 12:30, 20:45
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", lambda m: clock(int(m.group(1)), int(m.group(2))), t)
    # ordinals: 1st, 29th
    t = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: num2words(int(m.group(1)), lang="en", to="ordinal"), t)
    # numbers with units: 25%, 10 km, 5 kg
    unit_re = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))
    t = re.sub(rf"({NUM})\s?({unit_re})(?![A-Za-z])", lambda m: f"{number(m.group(1))} {UNITS[m.group(2).lower()]}", t, flags=re.I)
    # years: 1990, 2026 (standalone four-digit numbers in a plausible range)
    t = re.sub(r"(?<![\d,.])\b(1[1-9]\d\d|20\d\d)\b(?!\d|[.,]\d)", lambda m: num2words(int(m.group(1)), lang="en", to="year"), t)
    # phone numbers and codes (a leading zero or seven digits and more): digit by digit
    t = re.sub(r"(?<![\d.,])(0\d{4,}|\d{7,})(?!\d|[.,]\d)", lambda m: " ".join("oh" if d == "0" else words(int(d)) for d in m.group(1)), t)
    # any remaining numbers; a minus only counts at a word start ("-3", not "covid-19")
    t = re.sub(rf"(?<![\w])({NUM})", lambda m: number(m.group(1)), t)
    # leftover symbols that would be read oddly
    t = t.replace("&", " and ").replace("+", " plus ").replace("=", " equals ").replace("/", " ")
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\s+([.,!?;:])", r"\1", t).strip()
    return t
