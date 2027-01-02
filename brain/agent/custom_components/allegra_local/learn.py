"""Self-improvement: she looks at what went wrong, proposes a note, tests it, and waits for a yes.

A note is only a line of text added to the model's instructions. Nothing else is ever changed, and nothing
is added until a person approves it. Everything here stays on the hub."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .brain import ACTIONS, MISS

FOLDER = "allegra_local"     # under the Home Assistant config folder
KEEP_TURNS = 1500
MAX_LESSONS = 30             # every note is read with the instructions, so they must stay few
MAX_PER_NIGHT = 5
CONTROLS = ("turn off the kitchen light", "set a timer for ten minutes", "what is the capital of France",
            "put milk on the shopping list", "skip this song", "so I like")
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
COMMAND = re.compile(r"^\W*(approve|reject)\s+(?:the\s+)?(?:suggestions?\s+)?(?:number\s+)?(all|\d+|one|two|to|three|four|five)\W*$", re.I)
ASK = re.compile(r"^\W*(what are your suggestions|read (me )?your suggestions|any suggestions)\W*$", re.I)
PROPOSAL = {"type": "object", "required": ["lesson", "action", "worth_it"], "additionalProperties": False, "properties": {
    "lesson": {"type": "string", "maxLength": 160}, "action": {"type": "string", "enum": ["none", *ACTIONS]},
    "worth_it": {"type": "boolean"}}}


def path(hass, name: str) -> Path:
    return Path(hass.config.path(FOLDER, name))


def read(file: Path) -> str:
    try:
        return file.read_text(encoding="utf-8")
    except OSError:
        return ""


def write(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def log_turn(file: Path, record: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    if file.stat().st_size > 600_000:
        write(file, "".join(file.read_text(encoding="utf-8").splitlines(keepends=True)[-KEEP_TURNS:]))


def turns(file: Path, since: str) -> list[dict]:
    found = []
    for line in read(file).splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("at", "") >= since:
            found.append(record)
    return found


def failures(records: list[dict]) -> list[dict]:
    """Turns worth learning from, each with what the person said next. Newest first."""
    found = []
    for n, record in enumerate(records):
        after = records[n + 1] if n + 1 < len(records) and records[n + 1].get("talk") == record.get("talk") else {}
        corrected = re.match(r"\W*(no\b|not\b|that'?s (not|wrong)|i (said|meant)|come on|wrong\b)", after.get("heard", ""), re.I)
        said = record.get("said", "")
        missed = said.startswith(MISS) and after.get("heard")   # a miss nobody followed up was most likely noise
        if corrected or record.get("failed") or missed or re.search(r"no match|couldn'?t|could not", said, re.I):
            found.append({**record, "next": after.get("heard", "")})
    return found[::-1]


def load_list(file: Path) -> list[dict]:
    try:
        return json.loads(read(file) or "[]")
    except ValueError:
        return []
