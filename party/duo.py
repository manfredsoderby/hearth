"""Games that work with two players: Quiz, Connections, Colour Match, Two of Us, Would You Rather
and Never Have I Ever.

Same contract as games.py: view(n) is one phone, view(None) is the TV and never holds a secret.
"""
import json
import os

import colour
import content
import judge
from base import Bad, Game, clean

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return json.load(f)


QUIZ, PUZZLES = load("quiz.json"), load("puzzles.json")["puzzles"]
_colours = None


def colours():
    global _colours
    if _colours is None:
        _colours = colour.Colours(os.path.join(HERE, "colours.csv"))
    return _colours


def secrets():
    found = [colours().find(name) for name in colour.SECRETS]
    return [c for c in found if c]


def fresh(memory, kind, items, key, rng, count):
    """`count` items not played yet; when they run out, the ones played longest ago come back first."""
    age = {k: i for i, k in enumerate(memory.get(kind))}
    pool = items[:]
    rng.shuffle(pool)
    pool.sort(key=lambda x: age.get(key(x), -1))
    return pool[:count]


class Quiz(Game):
    """A starter anyone may answer; whoever gets it first takes three bonus questions."""
    name, minimum = "quiz", 2
    STARTERS = 6

    def __init__(self, room):
        super().__init__(room)
        flagged = set(room.memory.get("flagged"))
        starters = [q for q in QUIZ["starters"] if q["q"] not in flagged]
        sets = [s for s in QUIZ["bonuses"] if not any(q["q"] in flagged for q in s["questions"])]
        self.starters = fresh(room.memory, "starters", starters, lambda q: q["q"], self.rng, self.STARTERS)
        self.sets = fresh(room.memory, "sets", sets, lambda s: s["area"], self.rng, self.STARTERS)
        self.number, self.used_sets = 0, 0
        self._starter()

    def _starter(self):
        q = self.starters[self.number]
        self.room.memory.add("starters", q["q"])
        self.phase, self.q, self.owner, self.wrong, self.passed = "starter", q, None, {}, set()
        self.bonus, self.at, self.right = None, 0, False

    def _check_starter(self):
        if set(self.room.numbers()) <= set(self.wrong) | self.passed:
            self.phase = "starter_done"

    def remove(self, n):
        self.wrong.pop(n, None)
        self.passed.discard(n)
        mine = n == self.owner
        if mine:
            self.owner = None
        if self.phase == "starter":
            self._check_starter()
        elif mine and self.phase != "done":
            self._advance()

    def _advance(self):
        self.number += 1
        if self.number >= len(self.starters):
            self.phase = "done"
        else:
            self._starter()

    def _next(self):
        if self.phase == "starter_done":
            if self.owner and self.used_sets < len(self.sets):
                self.bonus, self.at = self.sets[self.used_sets], 0
                self.used_sets += 1
                self.room.memory.add("sets", self.bonus["area"])
                self._bonus()
            else:
                self._advance()
        elif self.phase == "bonus_done":
            self.at += 1
            if self.at < len(self.bonus["questions"]):
                self._bonus()
            else:
                self._advance()

    def _bonus(self):
        self.phase, self.q, self.wrong, self.right = "bonus", self.bonus["questions"][self.at], {}, False

    def card(self):
        """Which question is on screen, so a late tap cannot land on the next one."""
        return self.number * 10 + (self.at + 1 if self.phase.startswith("bonus") else 0)

    def act(self, n, host, kind, data):
        if self.phase == "done" or data.get("card") != self.card():
            return
        text = clean(data.get("text"), 80)
        if self.phase == "starter":
            if n in self.wrong or n in self.passed:
                return
            if kind == "answer" and text:
                if judge.is_correct(self.q, text):
                    self.owner, self.phase = n, "starter_done"
                    self.room.award(n, 10)
                    return
                self.wrong[n] = text
                self._check_starter()
            elif kind == "pass":
                self.passed.add(n)
                self._check_starter()
        elif self.phase == "bonus":
            if n != self.owner and not (kind == "pass" and host):
                return
            if kind == "answer" and text:
                self.right = judge.is_correct(self.q, text)
                if self.right:
                    self.room.award(n, 5)
                else:
                    self.wrong[n] = text
                self.phase = "bonus_done"
            elif kind == "pass":
                self.phase = "bonus_done"
        elif kind == "next":
            self._next()
        elif kind == "count":
            # the judge was too strict: somebody else says the typed answer was right
            who = data.get("for")
            if type(who) is int and who in self.wrong and who != n:
                if self.phase == "starter_done":
                    if self.owner:
                        return
                    self.owner = who
                    self.room.award(who, 10)
                else:
                    self.right = True
                    self.room.award(who, 5)
                del self.wrong[who]
        elif kind == "flag":
            self.room.memory.add("flagged", self.q["q"])
            self._next()

    def view(self, n):
        v = {"phase": self.phase, "number": min(self.number + 1, len(self.starters)), "count": len(self.starters)}
        if self.phase == "done":
            return v
        v.update(card=self.card(), question=self.q["q"], owner=self.owner)
        if self.phase == "starter":
            v.update(missed=sorted(self.wrong), passed=sorted(self.passed))
        if self.phase.startswith("bonus"):
            v.update(area=self.bonus["area"], at=self.at + 1, of=len(self.bonus["questions"]))
        if self.phase.endswith("_done"):
            v.update(answer=judge.shown_answer(self.q), fact=self.q.get("fact", ""),
                     typed=[{"n": k, "text": t} for k, t in self.wrong.items()])
            if self.phase == "bonus_done":
                v["right"] = self.right
        return v


class Connections(Game):
    """A wall each, side by side, against one clock; then say what links each group, and the other player judges."""
    name, minimum = "connections", 2
    SECONDS = 120

    def __init__(self, room):
        super().__init__(room)
        self.round = 0
        self._deal()

    def _deal(self):
        players = self.room.numbers()
        puzzles = fresh(self.room.memory, "puzzles", PUZZLES, lambda p: p["title"], self.rng, min(len(players), len(PUZZLES)))
        self.walls = {}
        for i, n in enumerate(players):
            puzzle = puzzles[i % len(puzzles)]
            self.room.memory.add("puzzles", puzzle["title"])
            words = [w for g in puzzle["groups"] for w in g["items"]]
            self.rng.shuffle(words)
            self.walls[n] = {"puzzle": puzzle, "words": words, "solved": [], "note": "", "misses": 0,
                             "links": None, "judged": {}}
        self.round += 1
        self.phase, self.deadline = "play", self.room.now() + self.SECONDS

    def tick(self):
        if self.phase == "play" and self.room.now() >= self.deadline:
            self.phase = "name"
            return True
        return False

    def judge_of(self, n):
        """Who decides about n's answers: the next player with a wall."""
        order = list(self.walls)
        return order[(order.index(n) + 1) % len(order)] if len(order) > 1 else None

    def _check(self):
        walls = self.walls.values()
        if self.phase == "play" and all(len(w["solved"]) == 4 for w in walls):
            self.phase = "name"
        if self.phase == "name" and all(w["links"] is not None for w in walls):
            self.phase = "judge"
        if self.phase == "judge" and all(len(w["judged"]) == 4 for w in walls):
            self.phase = "done"
            for n, w in self.walls.items():
                if len(w["solved"]) == 4 and all(w["judged"].values()):
                    self.room.award(n, 2)

    def remove(self, n):
        self.walls.pop(n, None)
        if self.walls:
            self._check()

    def _accept(self, n, i, right):
        self.walls[n]["judged"][i] = right
        if right:
            self.room.award(n, 1)

    def act(self, n, host, kind, data):
        if data.get("card") != self.round:
            return
        wall = self.walls.get(n)
        if kind == "next" and self.phase == "done":
            self._deal()
        elif kind == "move_on" and host:          # somebody has put the phone down
            if self.phase == "name":
                for w in self.walls.values():
                    w["links"] = w["links"] or [""] * 4
                    for i, text in enumerate(w["links"]):
                        if not text:
                            w["judged"][i] = False
                self.phase = "judge"
                self._check()
            elif self.phase == "judge":
                for w in self.walls.values():
                    for i in range(4):
                        w["judged"].setdefault(i, False)
                self._check()
        elif kind == "group" and self.phase == "play" and wall:
            picked = data.get("words")
            if not (isinstance(picked, list) and len(picked) == 4 and all(isinstance(w, str) for w in picked)
                    and len(set(picked)) == 4 and set(picked) <= set(wall["words"])):
                raise Bad("Pick four of the words.")
            groups = wall["puzzle"]["groups"]
            best = max(range(4), key=lambda i: len(set(picked) & set(groups[i]["items"])))
            hit = len(set(picked) & set(groups[best]["items"]))
            if hit < 4:
                wall["misses"] += 1
                wall["note"] = "One away!" if hit == 3 else "Not a group."
                return
            self._solve(n, best)
            wall["note"] = "Yes! One point."
            if len(wall["solved"]) == 3:          # the last four are what is left, but only three were found
                self._solve(n, next(i for i in range(4) if i not in wall["solved"]))
            self._check()
        elif kind == "name" and self.phase == "name" and wall and wall["links"] is None:
            got = data.get("links")
            if not (isinstance(got, list) and len(got) == 4):
                raise Bad("Send all four, empty is fine.")
            wall["links"] = [""] * 4
            for i, text in zip(self._order(wall), got):
                wall["links"][i] = clean(text, 60)
                right = judge.norm(wall["puzzle"]["groups"][i]["link"])
                if not wall["links"][i]:
                    wall["judged"][i] = False
                elif judge.norm(wall["links"][i]) == right:
                    self._accept(n, i, True)
            self._check()
        elif kind == "judge" and self.phase == "judge":
            who, i = data.get("for"), data.get("group")
            if (type(who) is int and type(i) is int and who in self.walls and self.judge_of(who) == n
                    and 0 <= i < 4 and i not in self.walls[who]["judged"]):
                self._accept(who, i, data.get("right") is True)
                self._check()

    def _solve(self, n, i):
        wall = self.walls[n]
        wall["solved"].append(i)
        wall["words"] = [w for w in wall["words"] if w not in wall["puzzle"]["groups"][i]["items"]]
        self.room.award(n, 1)

    @staticmethod
    def _order(wall):
        return wall["solved"] + [i for i in range(4) if i not in wall["solved"]]

    def view(self, n):
        shown = self.phase in ("judge", "done")
        walls = []
        for who, w in self.walls.items():
            groups = []
            for i in (self._order(w) if self.phase != "play" else w["solved"]):
                g = w["puzzle"]["groups"][i]
                x = {"id": i, "level": g["level"], "items": g["items"], "found": i in w["solved"]}
                if shown:
                    x.update(link=g["link"], said=w["links"][i], right=w["judged"].get(i))
                groups.append(x)
            v = {"n": who, "groups": groups, "words": w["words"] if self.phase == "play" else [], "note": w["note"],
                 "sent": w["links"] is not None, "judge": self.judge_of(who)}
            if self.phase == "done":
                v["fact"] = w["puzzle"].get("fact", "")
            walls.append(v)
        v = {"phase": self.phase, "card": self.round, "walls": walls}
        if self.phase == "play":
            v["seconds"] = max(0.0, self.deadline - self.room.now())
        return v


class ColourMatch(Game):
    """A secret colour; guess by colour name. Closest after five guesses each takes the round."""
    name, minimum = "colour", 2
    ROUNDS, GUESSES = 3, 5
    CLOSE = 95        # near enough: ends the round

    def __init__(self, room):
        super().__init__(room)
        self.number = 0
        self._deal()

    def _deal(self):
        self.secret = self.rng.choice(secrets())
        self.phase, self.guesses, self.winners, self.stopped = "guess", [], [], set()
        self.number += 1

    def _used(self, n):
        return sum(1 for g in self.guesses if g["n"] == n)

    def _check(self):
        exact = any(g["score"] >= self.CLOSE for g in self.guesses)
        if not exact and not all(p in self.stopped or self._used(p) >= self.GUESSES for p in self.room.numbers()):
            return
        self.phase = "result"
        if not self.guesses:
            return
        best = max(g["score"] for g in self.guesses)
        self.winners = sorted({g["n"] for g in self.guesses if g["score"] == best})
        for n in self.winners:
            self.room.award(n, 3 if exact else 1)

    def remove(self, n):
        self.guesses = [g for g in self.guesses if g["n"] != n]
        if self.phase == "guess":
            self._check()

    def act(self, n, host, kind, data):
        if data.get("card") != self.number:
            return
        if self.phase == "result":
            if kind == "next":
                if self.number >= self.ROUNDS:
                    self.phase = "done"
                else:
                    self._deal()
            return
        if self.phase != "guess":
            return
        if kind == "stop":
            self.stopped.add(n)
            self._check()
        elif kind == "guess" and n not in self.stopped and self._used(n) < self.GUESSES:
            text = clean(data.get("text"), 60)
            found = colours().find(text)
            if not found:
                close = colours().close(text) if text else []
                raise Bad("I don't know that colour." + (" Try: %s." % ", ".join(close) if close else ""))
            name, code = found
            if any(g["n"] == n and g["hex"] == code for g in self.guesses):
                raise Bad("You already guessed that colour.")
            exact = code == self.secret[1]
            score = 100.0 if exact else min(99.9, colour.percent(code, self.secret[1]))
            self.guesses.append({"n": n, "name": name, "hex": code, "score": score, "exact": exact,
                                 "go": "" if exact else colour.toward(code, self.secret[1])})
            self._check()

    def view(self, n):
        v = {"phase": self.phase, "card": self.number, "count": self.ROUNDS, "each": self.GUESSES,
             "hint": "The secret is in the %s family." % colour.family(self.secret[1]),
             "guesses": sorted(self.guesses, key=lambda g: -g["score"]), "stopped": sorted(self.stopped)}
        if self.phase in ("result", "done"):
            v.update(secret={"name": self.secret[0], "hex": self.secret[1]}, winners=self.winners)
        return v


class TwoOfUs(Game):
    """One picks their own answer out of four; the others guess which they picked."""
    name, minimum = "us", 2
    COUNT = 8

    def __init__(self, room):
        super().__init__(room)
        self.questions = fresh(room.memory, "us", content.ABOUT_US, lambda q: q[0], self.rng, self.COUNT)
        self.order = room.numbers()
        self.rng.shuffle(self.order)
        self.number = 0
        self._ask()

    def _ask(self):
        self.phase, self.picks = "answer", {}
        self.question, self.options = self.questions[self.number]
        self.room.memory.add("us", self.question)
        self.about = self.order[self.number % len(self.order)]

    def add(self, n):
        if n not in self.order:
            self.order.append(n)

    def remove(self, n):
        if n not in self.order:
            return
        self.order.remove(n)
        self.picks.pop(n, None)
        if n == self.about and self.order:
            self.about = self.order[self.number % len(self.order)]
            self.phase, self.picks = "answer", {}
        elif self.phase == "answer":
            self._check()

    def _check(self):
        players = self.room.numbers()
        if len(players) >= 2 and set(players) <= set(self.picks):
            self.phase = "reveal"
            for p, pick in self.picks.items():
                if p != self.about and pick == self.picks[self.about]:
                    self.room.award(p, 1)

    def act(self, n, host, kind, data):
        if self.phase == "done" or data.get("card") != self.number:
            return
        if self.phase == "answer":
            pick = data.get("pick")
            if kind == "answer" and type(pick) is int and 0 <= pick < len(self.options):
                self.picks[n] = pick
                self._check()
        elif kind == "next":
            if self.number + 1 >= len(self.questions):
                self.phase = "done"
            else:
                self.number += 1
                self._ask()

    def view(self, n):
        v = {"phase": self.phase, "number": self.number + 1, "card": self.number, "count": len(self.questions),
             "question": self.question, "options": self.options, "about": self.about, "answered": sorted(self.picks)}
        if n:
            v["mine"] = self.picks.get(n)
        if self.phase == "reveal":
            v["picks"] = [{"n": p, "pick": i} for p, i in self.picks.items()]
        return v


class Pick(Game):
    """Everyone picks one of two. With two players, each also guesses what the other picked."""
    minimum = 2
    COUNT = 10

    def __init__(self, room):
        super().__init__(room)
        flagged = set(room.memory.get("flagged"))
        bank = [q for q in self.bank() if q[0] not in flagged]
        self.questions = fresh(room.memory, self.name, bank, lambda q: q[0], self.rng, self.COUNT)
        self.number = 0
        self._ask()

    def _ask(self):
        self.phase, self.picks, self.guesses = "answer", {}, {}
        self.guessing = len(self.room.numbers()) == 2
        self.question, self.options = self.questions[self.number]
        self.room.memory.add(self.name, self.question)

    def add(self, n):
        self.guessing = False          # "the other one" only makes sense with two

    def remove(self, n):
        self.picks.pop(n, None)
        self.guesses.pop(n, None)
        if self.phase == "answer":
            self._check()

    def _check(self):
        players = self.room.numbers()
        if len(players) < 2 or not set(players) <= set(self.picks):
            return
        self.phase = "reveal"
        if self.guessing and len(players) == 2:
            for p in players:
                other = players[1] if p == players[0] else players[0]
                if self.guesses.get(p) == self.picks[other]:
                    self.room.award(p, 1)

    def _advance(self):
        if self.number + 1 >= len(self.questions):
            self.phase = "done"
        else:
            self.number += 1
            self._ask()

    def act(self, n, host, kind, data):
        if self.phase == "done" or data.get("card") != self.number:
            return
        if self.phase == "answer":
            mine, guess = data.get("mine"), data.get("guess")
            if kind == "skip":
                self._advance()
            elif kind == "pick" and type(mine) is int and mine in (0, 1):
                if self.guessing:
                    if not (type(guess) is int and guess in (0, 1)):
                        return
                    self.guesses[n] = guess
                self.picks[n] = mine
                self._check()
        elif kind == "next":
            self._advance()
        elif kind == "flag":
            self.room.memory.add("flagged", self.question)
            self._advance()

    def view(self, n):
        v = {"phase": self.phase, "number": self.number + 1, "card": self.number, "count": len(self.questions),
             "question": self.question, "options": self.options, "guessing": self.guessing,
             "answered": sorted(self.picks)}
        if n:
            v["mine"], v["guess"] = self.picks.get(n), self.guesses.get(n)
        if self.phase == "reveal":
            v["picks"] = [{"n": p, "pick": i, "guess": self.guesses.get(p)} for p, i in self.picks.items()]
        return v


class WouldYouRather(Pick):
    name = "rather"

    def bank(self):
        return [("%s / %s" % pair, list(pair)) for pair in content.RATHER]


class NeverHaveIEver(Pick):
    name = "never"

    def bank(self):
        return [(line, ["I have", "Never"]) for line in content.NEVER]


GAMES = (Quiz, Connections, ColourMatch, TwoOfUs, WouldYouRather, NeverHaveIEver)
