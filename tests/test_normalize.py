import sys
sys.path.insert(0, "vera")
from normalize import normalize

CASES = [
    ("It's 12:30 and -3°C outside.", "It's half past twelve and minus three degrees outside."),
    ("It is -3.2 °C in the living room.", "It is minus three point two degrees in the living room."),
    ("The bill was €45.50.", "The bill was forty-five euros fifty."),
    ("That costs $20.", "That costs twenty dollars."),
    ("It's £1.", "It's one pound."),
    ("Groceries came to 450 kr.", "Groceries came to four hundred and fifty kronor."),
    ("Your train leaves at 8:10.", "Your train leaves at eight ten."),
    ("The meeting is at 20:45.", "The meeting is at twenty forty-five."),
    ("Dinner at 7:00.", "Dinner at seven o'clock."),
    ("In 2026 there were 1,250 visitors.", "In twenty twenty-six there were one thousand two hundred and fifty visitors."),
    ("Battery at 25%.", "Battery at twenty-five percent."),
    ("It's 10 km away.", "It's ten kilometres away."),
    ("Today is the 29th.", "Today is the twenty-ninth."),
    ("It's *really* cold today 🙂.", "It's really cold today."),
    ("**Done.** Lights are off.", "Done. Lights are off."),
    ("Timer set for 10 minutes.", "Timer set for ten minutes."),
    ("Pi is about 3.14.", "Pi is about three point one four."),
    ("The wind is 12 km/h.", "The wind is twelve kilometres per hour."),
    ("Covid-19 cases fell.", "Covid-nineteen cases fell."),
    ("Rock & roll.", "Rock and roll."),
    ("It happened in 2026.", "It happened in twenty twenty-six."),
    ("It costs 2,500 kr.", "It costs two thousand five hundred kronor."),
    ("Call 0701234567.", "Call oh seven oh one two three four five six seven."),
    ("The 3 lamps in room 2 are on.", "The three lamps in room two are on."),
]
bad = 0
for src, want in CASES:
    got = normalize(src)
    ok = got == want
    bad += not ok
    print(("ok  " if ok else "FAIL"), repr(src), "->", repr(got) + ("" if ok else f"   (wanted {want!r})"))
print(f"\n{len(CASES) - bad}/{len(CASES)} passed")
