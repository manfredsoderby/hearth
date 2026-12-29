"""The login in front of the outside address. Passwords are chosen on the hub, behind Home Assistant's own login."""
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path

COOKIE = "clubhouse"
SESSION_S = 90 * 24 * 3600
SHORTEST = 10
WINDOW_S, PER_ADDRESS, OVERALL = 900, 8, 40     # wrong passwords allowed per 15 minutes


def scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1).hex()


class Auth:
    def __init__(self, folder, clock=time.time):
        self.file, self.clock, self.fails = Path(folder) / "auth.json", clock, []
        try:
            self.d = json.loads(self.file.read_text())
        except FileNotFoundError:
            self.d = {"users": {}, "sessions": {}}

    def save(self):
        tmp = self.file.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps(self.d))
        tmp.replace(self.file)

    def set_password(self, name, password):
        name = name.strip().lower()
        if not name or len(password) < SHORTEST:
            raise ValueError(f"At least {SHORTEST} characters.")
        salt = secrets.token_bytes(16)
        self.d["users"][name] = {"salt": salt.hex(), "hash": scrypt(password, salt)}
        self.d["sessions"] = {k: v for k, v in self.d["sessions"].items() if v["user"] != name}
        self.save()

    def has(self, name):
        return name.strip().lower() in self.d["users"]

    def blocked(self, address):
        self.fails = [f for f in self.fails if self.clock() - f[0] < WINDOW_S]
        return len(self.fails) >= OVERALL or sum(f[1] == address for f in self.fails) >= PER_ADDRESS

    def login(self, name, password, address):
        """A new session token, or None."""
        if self.blocked(address):
            return None
        name = name.strip().lower()
        user = self.d["users"].get(name)
        salt = bytes.fromhex(user["salt"]) if user else b"x" * 16      # same work for unknown names
        good = hmac.compare_digest(scrypt(password, salt), user["hash"] if user else "0" * 128)
        if not (user and good):
            self.fails.append((self.clock(), address))
            return None
        token = secrets.token_urlsafe(32)
        now = self.clock()
        self.d["sessions"] = {k: v for k, v in self.d["sessions"].items() if v["until"] > now}
        self.d["sessions"][hashlib.sha256(token.encode()).hexdigest()] = {"user": name, "until": now + SESSION_S}
        self.save()
        return token

    def user(self, token):
        s = self.d["sessions"].get(hashlib.sha256((token or "").encode()).hexdigest())
        return s["user"] if s and s["until"] > self.clock() else None
