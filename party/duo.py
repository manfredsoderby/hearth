"""Games that work with two players: Quiz, Connections, Colour Match and Two of Us.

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
    """Sixteen words, four hidden groups. Take turns; a right group scores and you go again."""
    name, minimum = "connections", 2
    MISTAKES = 4

    def __init__(self, room):
        super().__init__(room)
        self.turn = self.rng.choice(room.numbers())
        self.round = 0
        self._deal()

    def _deal(self):
        self.puzzle = fresh(self.room.memory, "puzzles", PUZZLES, lambda p: p["title"], self.rng, 1)[0]
        self.room.memory.add("puzzles", self.puzzle["title"])
        self.words = [w for g in self.puzzle["groups"] for w in g["items"]]
        self.rng.shuffle(self.words)
        self.phase, self.solved, self.mistakes, self.note, self.tried = "play", [], 0, "", []
        self.round += 1

    def _pass_turn(self):
        order = self.room.numbers()
        self.turn = order[(order.index(self.turn) + 1) % len(order)] if self.turn in order else order[0]

    def remove(self, n):
        if n == self.turn and self.room.numbers():
            self.turn = self.room.numbers()[0]

    def act(self, n, host, kind, data):
        if data.get("card") != self.round:
            return
        if self.phase == "done":
            if kind == "next":
                self._deal()
                self._pass_turn()
            return
        if kind == "skip_player" and n != self.turn:
            self._pass_turn()
            return
        if kind != "group" or n != self.turn:
            return
        picked = data.get("words")
        if not (isinstance(picked, list) and len(picked) == 4 and all(isinstance(w, str) for w in picked)
                and len(set(picked)) == 4 and set(picked) <= set(self.words)):
            raise Bad("Pick four of the words.")
        if set(picked) in self.tried:
            raise Bad("That one has been tried.")
        groups = self.puzzle["groups"]
        best = max(range(4), key=lambda i: len(set(picked) & set(groups[i]["items"])))
        hit = len(set(picked) & set(groups[best]["items"]))
        if hit == 4:
            self._solve(best)
            self.note = "Yes! One point."
            self.room.award(n, 1)
            if len(self.solved) == 3:          # the last four are what is left
                self._solve(next(i for i in range(4) if i not in self.solved))
                self.phase = "done"
        else:
            self.tried.append(set(picked))
            self.mistakes += 1
            self.note = "One away!" if hit == 3 else "Not a group."
            if self.mistakes >= self.MISTAKES:
                self.phase = "done"
            else:
                self._pass_turn()

    def _solve(self, i):
        self.solved.append(i)
        self.words = [w for w in self.words if w not in self.puzzle["groups"][i]["items"]]

    def view(self, n):
        def show(i, found):
            g = self.puzzle["groups"][i]
            return {"link": g["link"], "level": g["level"], "items": g["items"], "found": found}
        v = {"phase": self.phase, "card": self.round, "turn": self.turn, "words": self.words, "note": self.note,
             "mistakes_left": self.MISTAKES - self.mistakes, "groups": [show(i, True) for i in self.solved]}
        if self.phase == "done":
            v["groups"] += [show(i, False) for i in range(4) if i not in self.solved]
            v["words"] = []
            v["fact"] = self.puzzle.get("fact", "")
        return v


class ColourMatch(Game):
    """A secret colour; guess by colour name. Closest after five guesses each takes the round."""
    name, minimum = "colour", 2
    ROUNDS, GUESSES = 3, 5

    def __init__(self, room):
        super().__init__(room)
        self.number = 0
        self._deal()

    def _deal(self):
        self.secret = colours().by_name[self.rng.choice(colours().names)]
        self.phase, self.guesses, self.winners, self.stopped = "guess", [], [], set()
        self.number += 1

    def _used(self, n):
        return sum(1 for g in self.guesses if g["n"] == n)

    def _check(self):
        exact = any(g["exact"] for g in self.guesses)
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
            self.guesses.append({"n": n, "name": name, "hex": code, "score": score, "exact": exact})
            self._check()

    def view(self, n):
        light = colour.hsl(self.secret[1])[2]
        shade = "dark" if light < 0.35 else "light" if light > 0.65 else "neither dark nor light"
        v = {"phase": self.phase, "card": self.number, "count": self.ROUNDS, "each": self.GUESSES,
             "hint": "It is in the %s family, and %s." % (colour.family(self.secret[1]), shade),
             "guesses": sorted(self.guesses, key=lambda g: -g["score"]), "stopped": sorted(self.stopped)}
        if self.phase in ("result", "done"):
            v.update(secret={"name": self.secret[0], "hex": self.secret[1]}, winners=self.winners)
        return v


class TwoOfUs(Game):
    """One answers about themselves, the others predict what they will say."""
    name, minimum = "us", 2
    COUNT = 8

    def __init__(self, room):
        super().__init__(room)
        self.questions = fresh(room.memory, "us", content.ABOUT_US, lambda q: q, self.rng, self.COUNT)
        self.order = room.numbers()
        self.rng.shuffle(self.order)
        self.number = 0
        self._ask()

    def _ask(self):
        self.phase, self.answers, self.judged = "answer", {}, {}
        self.question = self.questions[self.number]
        self.room.memory.add("us", self.question)
        self.about = self.order[self.number % len(self.order)]

    def add(self, n):
        if n not in self.order:
            self.order.append(n)

    def remove(self, n):
        if n not in self.order:
            return
        self.order.remove(n)
        self.answers.pop(n, None)
        self.judged.pop(n, None)
        if n == self.about and self.order:
            self.about = self.order[self.number % len(self.order)]
            self.phase, self.answers, self.judged = "answer", {}, {}
        elif self.phase == "answer":
            self._check()

    def _check(self):
        players = self.room.numbers()
        if len(players) >= 2 and set(players) <= set(self.answers):
            self.phase = "reveal"
            for p, text in self.answers.items():
                if p != self.about and judge.norm(text) == judge.norm(self.answers[self.about]):
                    self._judge(p, True)

    def _judge(self, p, right):
        self.judged[p] = right
        if right:
            self.room.award(p, 1)

    def act(self, n, host, kind, data):
        if self.phase == "done" or data.get("card") != self.number:
            return
        if self.phase == "answer":
            text = clean(data.get("text"), 100)
            if kind == "answer" and text:
                self.answers[n] = text
                self._check()
        elif kind == "judge":
            who = data.get("for")
            if n == self.about and type(who) is int and who in self.answers and who != n and who not in self.judged:
                self._judge(who, data.get("right") is True)
        elif kind == "next":
            if self.number + 1 >= len(self.questions):
                self.phase = "done"
            else:
                self.number += 1
                self._ask()

    def view(self, n):
        v = {"phase": self.phase, "number": self.number + 1, "card": self.number, "count": len(self.questions),
             "question": self.question, "about": self.about, "answered": sorted(self.answers)}
        if n:
            v["mine"] = self.answers.get(n)
        if self.phase == "reveal":
            v["answers"] = [{"n": p, "text": t, "right": self.judged.get(p)} for p, t in self.answers.items()]
        return v


GAMES = (Quiz, Connections, ColourMatch, TwoOfUs)
