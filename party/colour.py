"""Colour names and how alike two colours look; taken from the household's Colourdle app.

colours.csv is the MIT-licensed color-name-list (see COLOUR-NAMES-LICENSE.txt).
"""
import csv
import difflib
import math

from judge import norm


def to_rgb(hexcode):
    h = hexcode.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def to_lab(hexcode):
    def lin(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in to_rgb(hexcode))
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def percent(guess_hex, secret_hex):
    a, b = to_lab(guess_hex), to_lab(secret_hex)
    d = math.sqrt(sum((p - q) ** 2 for p, q in zip(a, b)))
    return round(max(0.0, 100.0 - d), 1)


def hsl(hexcode):
    r, g, b = (c / 255.0 for c in to_rgb(hexcode))
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    if mx == mn:
        return 0.0, 0.0, l
    d = mx - mn
    s = d / (2 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        h = ((g - b) / d) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60, s, l


def family(hexcode):
    h, s, l = hsl(hexcode)
    if l < 0.08:
        return "black"
    if l > 0.94:
        return "white"
    if s < 0.1:
        return "grey"
    if 15 <= h < 50 and l < 0.45 and s < 0.85:
        return "brown"
    for top, name in ((15, "red"), (45, "orange"), (70, "yellow"), (160, "green"), (195, "cyan"), (255, "blue"), (290, "purple"),
                      (335, "pink"), (361, "red")):
        if h < top:
            return name
    return "red"


class Colours:
    def __init__(self, path):
        self.by_name = {}                 # norm -> (name, hex)
        with open(path, encoding="utf-8", newline="") as f:
            r = csv.reader(f)
            next(r, None)
            for row in r:
                if len(row) >= 2:
                    self.by_name.setdefault(norm(row[0]), (row[0], row[1].lower()))
        self.names = list(self.by_name)

    def find(self, text):
        return self.by_name.get(norm(text))

    def close(self, text, n=3):
        t = norm(text)
        cands = [k for k in self.names if k[:1] == t[:1] and abs(len(k) - len(t)) <= 4] or self.names
        found = difflib.get_close_matches(t, cands, n=n, cutoff=0.7)
        found += [k for k in self.names if t and t in k.split() and k not in found]
        return [self.by_name[k][0] for k in found[:n]]

    def search(self, text, n=30):
        """Names holding every word of `text`, best first: the name itself, then names that start with it."""
        t = norm(text)
        words = t.split()
        if not words:
            return [self.by_name[norm(b)] for b in BASICS if norm(b) in self.by_name]
        found = [k for k in self.names if all(w in k for w in words)]
        found.sort(key=lambda k: (k != t, not k.startswith(t), not all(w in k.split() for w in words), len(k), k))
        return [self.by_name[k] for k in found[:n]]


# what the list shows before anything is typed
BASICS = ("Red Orange Yellow Green Cyan Blue Purple Pink Brown Black White Grey Teal Navy Olive Maroon Lime Turquoise "
          "Lavender Beige Gold Coral Salmon Magenta").split()

# The secret is always one of these: clear colours with names people know, so it can be found.
SECRETS = """Red|Crimson|Scarlet|Ruby|Cherry|Tomato|Brick Red|Maroon|Burgundy|Wine|Raspberry|Strawberry|Coral|Salmon|Peach|
Apricot|Tangerine|Orange|Pumpkin|Carrot|Burnt Orange|Rust|Terracotta|Amber|Mustard|Gold|Yellow|Lemon|Canary|Sunflower|Banana|
Lime|Chartreuse|Olive|Moss Green|Avocado|Pistachio|Grass Green|Kelly Green|Green|Emerald|Forest Green|Pine Green|Jade|Mint|
Sea Green|Teal|Turquoise|Aqua|Cyan|Sky Blue|Cornflower Blue|Azure|Cerulean|Cobalt|Royal Blue|Blue|Navy|Sapphire|Denim|
Indigo|Violet|Purple|Plum|Eggplant|Grape|Orchid|Lavender|Lilac|Amethyst|Magenta|Fuchsia|Hot Pink|Pink|Rose|Bubblegum|
Flamingo|Watermelon|Brown|Chocolate|Coffee|Cinnamon|Caramel|Chestnut|Mahogany""".replace("\n", "").split("|")


def toward(guess_hex, secret_hex):
    """Which way to move from a guess, in plain words; empty when it is very close."""
    a, b = to_lab(guess_hex), to_lab(secret_hex)
    say = []
    if abs(b[0] - a[0]) > 8:
        say.append("lighter" if b[0] > a[0] else "darker")
    ca, cb = math.hypot(a[1], a[2]), math.hypot(b[1], b[2])
    if abs(cb - ca) > 15:
        say.append("stronger" if cb > ca else "softer")
    if ca > 12 and cb > 12:
        ha, hb = hsl(guess_hex)[0], hsl(secret_hex)[0]
        d = (hb - ha + 540) % 360 - 180
        if abs(d) > 9:
            wheel = ((0, "red"), (30, "orange"), (60, "yellow"), (120, "green"), (180, "turquoise"), (240, "blue"),
                     (280, "purple"), (325, "pink"))
            if d > 0:
                name = next((nm for h, nm in wheel if h > ha + 9), "red")
            else:
                name = next((nm for h, nm in reversed(wheel) if h < ha - 9), "pink")
            say.append("more towards " + name)
    return ", ".join(say)
