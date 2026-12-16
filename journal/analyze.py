#!/usr/bin/env python3
"""Summary of Allegra's analysis store (conversations.jsonl and conversations.1.jsonl). Pure standard library.
Run on a copy of the files (the Mac pulls them, the hub never pushes):
    python3 analyze.py path/to/folder [--days 7]
Shows: requests per day, local vs Claude, failures, the actions that fell through to Claude (candidates to make
local), the most repeated requests, and slow replies."""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path


def load(folder):
    rows = []
    for name in ("conversations.1.jsonl", "conversations.jsonl"):
        p = Path(folder) / name
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def main(argv):
    folder = next((a for a in argv if not a.startswith("--")), ".")
    days = int(argv[argv.index("--days") + 1]) if "--days" in argv else 7
    rows = load(folder)
    cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    rows = [r for r in rows if r.get("t", "") >= cutoff]
    if not rows:
        print("no rows in the last", days, "days")
        return 0
    print(f"{len(rows)} requests in the last {days} days")
    print("per day:", dict(sorted(Counter(r["t"][:10] for r in rows).items())))
    print("path:", dict(Counter(r["path"] for r in rows)), "| via:", dict(Counter(r["via"] for r in rows)))
    bad = [r for r in rows if not r.get("ok", True)]
    print(f"failed: {len(bad)}")
    for r in bad[-10:]:
        print("  ", r["t"][:16], "|", r["words"][:70], "|", r.get("what") or r.get("type"))
    fell = [r for r in rows if r["path"] == "claude" and r.get("type") == "action_done"]
    print(f"actions that went to Claude: {len(fell)}")
    for words, n in Counter(r["words"].lower() for r in fell).most_common(10):
        print(f"  {n}x {words[:80]}")
    print("most repeated requests:")
    for words, n in Counter(r["words"].lower() for r in rows).most_common(10):
        print(f"  {n}x {words[:80]}")
    slow = sorted((r for r in rows if r.get("ms")), key=lambda r: -r["ms"])[:5]
    print("slowest:", [(r["ms"], r["path"], r["words"][:40]) for r in slow])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
