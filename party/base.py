"""What every game shares."""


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
