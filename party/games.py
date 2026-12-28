"""The games. No network code here: each game takes actions from players and builds what one screen may see.

A player is addressed by a small public number `n`; secret ids never reach this module.
view(n) is what that player's phone gets; view(None) is the TV and must never hold a secret.
"""
import random

import content


class Bad(Exception):
    """An action that is not allowed right now; the message is shown to the player."""


def clean(text, limit):
    if not isinstance(text, str):
        return ""
    return " ".join("".join(c for c in text if c.isprintable()).split())[:limit]


class Game:
    name = ""
    minimum = 2

    def __init__(self, room):
        self.room, self.rng = room, room.rng

    def add(self, n):
        """A player joined while the game runs."""

    def remove(self, n):
        """A player was removed by the host."""

    def tick(self):
        """Run anything time has made due; returns True when something changed."""
        return False


class Fishbowl(Game):
    name, minimum = "fishbowl", 4
    ROUNDS = ("Describe it: say anything except the words on the card.",
              "One word: say a single word, once.",
              "Charades: act it out. No sounds, no talking.")
    TURN = 60
    PER_PLAYER = 3

    def __init__(self, room):
        super().__init__(room)
        order = room.numbers()
        self.rng.shuffle(order)
        self.teams = [order[0::2], order[1::2]]
        self.words = {}          # n -> list of words
        self.ideas = {}          # n -> suggestions, fixed so the phone screen does not flicker
        self.phase = "write"
        self.cards, self.bowl, self.card = [], [], None
        self.round, self.score = 0, [0, 0]
        self.team, self.next_in = 0, [0, 0]
        self.giver, self.deadline, self.carry = None, 0, None
        self.got = []

    def add(self, n):
        if n not in self.teams[0] + self.teams[1]:
            min(self.teams, key=len).append(n)

    def remove(self, n):
        for i, t in enumerate(self.teams):
            if n in t:
                if t.index(n) < self.next_in[i]:
                    self.next_in[i] -= 1
                t.remove(n)
        self.words.pop(n, None)
        if n == self.giver and self.phase in ("ready", "turn"):
            self.carry = None
            self._hand_over()

    def _team_of(self, n):
        return 0 if n in self.teams[0] else 1 if n in self.teams[1] else None

    def _pick_giver(self):
        t = self.teams[self.team] or self.teams[1 - self.team]
        if not t:
            return None
        i = self.next_in[self.team] % len(t)
        self.next_in[self.team] = i + 1
        return t[i]

    def _hand_over(self):
        self.team = 1 - self.team
        self.giver = self._pick_giver()
        self.phase, self.card = "ready", None

    def _begin(self):
        self.cards = [w for ws in self.words.values() for w in ws]
        if len(self.cards) < 6:
            raise Bad("Need at least 6 words in the bowl.")
        self.bowl = list(range(len(self.cards)))
        self.team = self.rng.randrange(2)
        self.giver = self._pick_giver()
        self.phase = "ready"

    def _draw(self, avoid=None):
        choices = [c for c in self.bowl if c != avoid] or self.bowl
        self.card = self.rng.choice(choices)

    def _end_turn(self):
        self.phase, self.card = "turn_end", None

    def tick(self):
        if self.phase == "turn" and self.room.now() >= self.deadline:
            self._end_turn()
            return True
        return False

    def act(self, n, host, kind, data):
        if self.phase == "write":
            if kind == "words":
                got = data.get("words")
                ws = [clean(w, 40) for w in got][:self.PER_PLAYER] if isinstance(got, list) else []
                ws = [w for w in ws if w]
                if len(ws) != self.PER_PLAYER:
                    raise Bad("Write all %d." % self.PER_PLAYER)
                self.words[n] = ws
                if set(self.teams[0] + self.teams[1]) <= set(self.words):
                    self._begin()
            elif kind == "start" and host:
                self._begin()
            elif kind == "shuffle" and host:
                order = self.teams[0] + self.teams[1]
                self.rng.shuffle(order)
                self.teams = [order[0::2], order[1::2]]
            return
        if self.phase == "ready":
            if kind == "go" and n == self.giver:
                self.got = []
                left, self.carry = self.carry or self.TURN, None
                self.deadline = self.room.now() + left
                self.phase = "turn"
                self._draw()
            elif kind == "skip_player" and host:
                self.carry = None
                self._hand_over()
            return
        if self.phase == "turn":
            # the card number guards against a double tap scoring two cards
            if kind in ("got", "pass") and n == self.giver and data.get("card") == self.card:
                if kind == "pass":
                    self._draw(avoid=self.card)
                    return
                self.bowl.remove(self.card)
                self.got.append(self.card)
                self.score[self._team_of(n)] += 1
                if self.bowl:
                    self._draw()
                    return
                left = self.deadline - self.room.now()
                if self.round == len(self.ROUNDS) - 1:
                    self.phase, self.card = "done", None
                else:
                    self.carry = left if left >= 5 else None
                    self.phase, self.card = "round_end", None
            elif kind == "stop" and (host or n == self.giver):
                self._end_turn()
            return
        if self.phase == "turn_end":
            if kind == "undo" and (host or n == self.giver) and data.get("card") in self.got:
                c = data["card"]
                self.got.remove(c)
                self.bowl.append(c)
                self.score[self._team_of(self.giver)] -= 1
            elif kind == "next" and (host or n == self.giver):
                self._hand_over()
            return
        if self.phase == "round_end" and kind == "next" and (host or n == self.giver):
            self.round += 1
            self.bowl = list(range(len(self.cards)))
            if self.carry:          # the same person carries on with the seconds left
                self.phase = "ready"
            else:
                self._hand_over()

    def view(self, n):
        v = {"phase": self.phase, "teams": self.teams, "score": self.score, "round": self.round,
             "rule": self.ROUNDS[self.round], "giver": self.giver, "team": self.team,
             "left": len(self.bowl), "total": len(self.cards), "need": self.PER_PLAYER}
        if self.phase == "write":
            v["written"] = sorted(self.words)
            v["mine"] = self.words.get(n) if n else None
            if n:
                v["ideas"] = self.ideas.setdefault(n, self.rng.sample(content.IDEAS, 3))
        if self.phase == "turn":
            v["seconds"] = max(0.0, self.deadline - self.room.now())
            v["got_count"] = len(self.got)
            if n and n == self.giver:
                v["card"] = {"id": self.card, "word": self.cards[self.card]}
        if self.phase == "ready":
            v["seconds"] = self.carry or self.TURN
        if self.phase in ("turn_end", "round_end", "done"):
            v["got"] = [{"id": c, "word": self.cards[c]} for c in self.got]
        return v


class FakeArtist(Game):
    name, minimum = "artist", 3
    LAPS = 2
    MAX_POINTS = 400

    def __init__(self, room):
        super().__init__(room)
        self.used, self.fake, self.drawing = set(), None, 0
        self._deal()

    def _deal(self):
        players = self.room.numbers()
        pool = [i for i in range(len(content.DRAWINGS)) if i not in self.used] or list(range(len(content.DRAWINGS)))
        i = self.rng.choice(pool)
        self.used.add(i)
        self.category, self.word = content.DRAWINGS[i]
        self.fake = self.rng.choice([p for p in players if p != self.fake] or players)
        self.order = players[:]
        self.rng.shuffle(self.order)
        self.phase, self.turn, self.strokes = "peek", 0, []
        self.ready, self.votes, self.guess, self.caught, self.right = set(), {}, None, False, None
        self.drawing += 1

    def add(self, n):
        pass        # joins from the next drawing

    def remove(self, n):
        if n not in self.order:
            return
        if n == self.fake or len(self.order) <= 2:
            self._deal()
            return
        i = self.order.index(n)
        mine = self.turn % len(self.order)
        lap = self.turn // len(self.order)
        self.order.remove(n)
        self.ready.discard(n)
        self.votes = {a: b for a, b in self.votes.items() if n not in (a, b)}
        if self.phase == "draw":
            self.turn = lap * len(self.order) + mine - (1 if i < mine else 0)
            self._check_drawn()
        elif self.phase == "vote":
            self._check_votes()

    def _drawer(self):
        return self.order[self.turn % len(self.order)] if self.phase == "draw" else None

    def _check_drawn(self):
        if self.turn >= self.LAPS * len(self.order):
            self.phase = "vote"

    def _check_votes(self, force=False):
        if not self.votes or (not force and len(self.votes) < len(self.order)):
            return
        tally = {}
        for target in self.votes.values():
            tally[target] = tally.get(target, 0) + 1
        top = max(tally.values())
        self.caught = [p for p, c in tally.items() if c == top] == [self.fake]   # a tie lets the fake go
        if self.caught:
            self.phase = "guess"
        else:
            self._finish()

    def _finish(self):
        self.phase = "result"
        if not self.caught or self.right:
            self.room.award(self.fake, 2)
        else:
            for p in self.order:
                if p != self.fake:
                    self.room.award(p, 1)

    def act(self, n, host, kind, data):
        if kind == "next" and host and self.phase == "result":
            if len(self.room.numbers()) < self.minimum:
                raise Bad("Not enough players.")
            self._deal()
        elif self.phase == "peek":
            if kind == "ready" and n in self.order:
                self.ready.add(n)
            if len(self.ready) == len(self.order) or (kind == "start" and host):
                self.phase = "draw"
        elif self.phase == "draw":
            if kind == "stroke" and n == self._drawer() and data.get("turn") == self.turn:
                pts = data.get("points")
                if not isinstance(pts, list) or not 2 <= len(pts) <= self.MAX_POINTS or not all(
                        isinstance(p, list) and len(p) == 2 and all(type(c) is int and 0 <= c <= 1000 for c in p) for p in pts):
                    raise Bad("Draw one line, then send it.")
                self.strokes.append({"n": n, "p": pts})
                self.turn += 1
                self._check_drawn()
            elif kind == "skip_player" and host:
                self.turn += 1
                self._check_drawn()
        elif self.phase == "vote":
            if kind == "vote" and n in self.order and data.get("for") in self.order and data["for"] != n:
                self.votes[n] = data["for"]
                self._check_votes()
            elif kind == "start" and host:
                self._check_votes(force=True)
        elif self.phase == "guess":
            if kind == "guess" and n == self.fake and clean(data.get("text"), 40):
                self.guess = clean(data.get("text"), 40)
            elif kind == "judge" and n != self.fake and (host or self.room.host == self.fake):
                self.right = data.get("right") is True
                self._finish()

    def view(self, n):
        v = {"phase": self.phase, "category": self.category, "order": self.order, "drawer": self._drawer(),
             "turn": self.turn, "laps": self.LAPS, "drawing": self.drawing, "strokes": self.strokes,
             "ready": sorted(self.ready), "voted": sorted(self.votes)}
        if n and n in self.order:
            v["you"] = "fake" if n == self.fake else "artist"
            if n != self.fake:
                v["word"] = self.word
            v["my_vote"] = self.votes.get(n)
        if self.phase in ("guess", "result"):
            v.update(fake=self.fake, guess=self.guess, votes=list(self.votes.values()))
        if self.phase == "guess" and n and n != self.fake:
            v["word"] = self.word
        if self.phase == "result":
            v.update(word=self.word, caught=self.caught, right=self.right)
        return v


class KnowYou(Game):
    name, minimum = "know", 3
    COUNT = 8

    def __init__(self, room):
        super().__init__(room)
        self.questions = self.rng.sample(content.QUESTIONS, self.COUNT + 4)   # spares for "another question"
        self.number = 0
        self._ask()

    def _ask(self):
        self.phase, self.answers, self.queue, self.at, self.guesses = "answer", {}, [], 0, {}
        self.question = self.questions.pop()

    def remove(self, n):
        self.answers.pop(n, None)
        self.guesses.pop(n, None)
        if n in self.queue:
            i = self.queue.index(n)
            self.queue.remove(n)
            if i < self.at:
                self.at -= 1
            elif i == self.at:
                self.guesses = {}
                if self.phase in ("guess", "reveal"):
                    self.phase = "guess"
                    if self.at >= len(self.queue):
                        self._after_answers()
        if self.phase == "answer":
            self._check_answers()
        elif self.phase == "guess":
            self._check_guesses()

    def _check_answers(self, force=False):
        everyone = set(self.room.numbers()) <= set(self.answers)
        if len(self.answers) >= 2 and (everyone or force):
            self.queue = list(self.answers)
            self.rng.shuffle(self.queue)
            self.phase = "guess"

    def _check_guesses(self, force=False):
        if not self.queue:
            return
        author = self.queue[self.at]
        waiting = [p for p in self.room.numbers() if p != author and p not in self.guesses]
        if not waiting or force:
            self.phase = "reveal"
            for who, picked in self.guesses.items():
                if picked == author:
                    self.room.award(who, 1)
                else:
                    self.room.award(author, 1)

    def _after_answers(self):
        self.number += 1
        if self.number >= self.COUNT:
            self.phase = "done"
        else:
            self._ask()

    def act(self, n, host, kind, data):
        if self.phase == "answer":
            if kind == "answer" and clean(data.get("text"), 140):
                self.answers[n] = clean(data.get("text"), 140)
                self._check_answers()
            elif kind == "start" and host:
                if len(self.answers) < 2:
                    raise Bad("Need at least 2 answers.")
                self._check_answers(force=True)
            elif kind == "skip" and host and self.questions:
                self._ask()
        elif self.phase == "guess":
            author = self.queue[self.at]
            if kind == "guess" and data.get("for") in self.queue:
                if n != author:          # the author taps too so nobody can tell; it is ignored
                    self.guesses[n] = data["for"]
                    self._check_guesses()
            elif kind == "start" and host:
                self._check_guesses(force=True)
        elif self.phase == "reveal" and kind == "next" and host:
            self.at += 1
            self.guesses = {}
            if self.at >= len(self.queue):
                self._after_answers()
            else:
                self.phase = "guess"

    def view(self, n):
        v = {"phase": self.phase, "question": self.question, "number": self.number + 1, "count": self.COUNT,
             "answered": sorted(self.answers), "guessed": sorted(self.guesses)}
        if n:
            v["mine"] = self.answers.get(n)
        if self.phase in ("guess", "reveal"):
            author = self.queue[self.at]
            v.update(answer=self.answers[author], authors=sorted(self.queue), at=self.at + 1, of=len(self.queue))
            if n:
                v["yours"] = n == author
                v["my_guess"] = self.guesses.get(n)
            if self.phase == "reveal":
                v.update(author=author, right=sorted(p for p, g in self.guesses.items() if g == author),
                         fooled=sum(1 for g in self.guesses.values() if g != author))
        return v


GAMES = {g.name: g for g in (Fishbowl, FakeArtist, KnowYou)}
# Games that live elsewhere: the TV only shows a QR code to their own page.
LINKS = {"puffer": ("Krillion Puffer Party", "https://krillion.io/party")}
