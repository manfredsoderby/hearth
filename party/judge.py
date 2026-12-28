"""Is a typed answer right? Forgiving about small slips; taken from the household's Trivia app."""
import difflib
import re
import unicodedata

FILLER = re.compile(r"^(?:(?:um+|uh+|er+|erm|hmm+|well|so|okay|ok|maybe|perhaps|probably|possibly|i think|i guess|i'd say|i would say|"
                    r"i say|my answer is|the answer is|is it|is that|it's|it is|that's|that is|that would be|would it be|could it be|"
                    r"it might be|it must be|surely|oh)\b[\s,.:;-]*)+", re.I)
ARTICLES = re.compile(r"^(?:the|a|an)\s+")
SMALL = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def norm(text):
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("&", " and ").replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text).replace("'", "")
    return " ".join(text.split())


def strip_filler(text):
    t = norm(text)
    t = FILLER.sub("", t + " ").strip()
    return ARTICLES.sub("", t).strip()


def as_number(text):
    """"37", "thirty seven", "a hundred and ten" -> float, or None when the text is not just a number."""
    t = strip_filler(text).replace("-", " ")
    if re.fullmatch(r"\d+(?: \d+)?(?:\.\d+)?", t) and " " not in t:
        return float(t)
    words = [w for w in t.split() if w != "and"]
    if not words:
        return None
    total, current, seen = 0, 0, False
    for w in words:
        if w in SMALL:
            current += SMALL[w]
        elif w in TENS:
            current += TENS[w]
        elif w == "hundred":
            current = max(current, 1) * 100
        elif w == "thousand":
            total += max(current, 1) * 1000
            current = 0
        elif re.fullmatch(r"\d+", w):
            current += int(w)
        else:
            return None
        seen = True
    return float(total + current) if seen else None


def has_phrase(given, phrase):
    """True when `phrase` (normalised words) appears in `given` as whole words, or a single long word is spelled close."""
    g, p = given.split(), phrase.split()
    if not p:
        return False
    n = len(p)
    for i in range(len(g) - n + 1):
        if g[i:i + n] == p:
            return True
    if n == 1 and len(p[0]) >= 5:
        return any(len(w) >= 4 and difflib.SequenceMatcher(None, w, p[0]).ratio() >= 0.86 for w in g)
    if n > 1 and len(phrase) >= 8:
        gj = " ".join(g)
        return difflib.SequenceMatcher(None, gj, phrase).ratio() >= 0.88
    return False


def is_correct(q, text):
    """Is the spoken/typed `text` an accepted answer to question dict `q`? One valid answer is enough."""
    given = strip_filler(text)
    if not given or re.match(r"^(?:not|no)\b", given):
        return False
    num = as_number(text)
    rng = q.get("numeric")
    if rng and num is not None:
        return float(rng.get("min", float("-inf"))) <= num <= float(rng.get("max", float("inf")))
    if q.get("all_of"):
        return all(any(has_phrase(given, norm(alt)) for alt in comp) for comp in q["all_of"])
    for a in q.get("answers", []):
        a_norm = ARTICLES.sub("", norm(a))
        an = as_number(a)
        if an is not None and num is not None:
            if an == num:
                return True
            continue
        if given == a_norm:
            return True
        if len(a_norm) >= 3 and has_phrase(given, a_norm):
            return True
        if q.get("person") and " " in a_norm and len(a_norm.split()[-1]) >= 4 and has_phrase(given, a_norm.split()[-1]):
            return True
        if len(a_norm) >= 6 and len(given) >= 6 and difflib.SequenceMatcher(None, given, a_norm).ratio() >= 0.88:
            return True
    return False


def shown_answer(q):
    if q.get("answers"):
        return q["answers"][0]
    return join_words([c[0] for c in q.get("all_of", [])])
