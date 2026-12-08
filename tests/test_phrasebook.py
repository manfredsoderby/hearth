"""Phrasebook tests: turns become lines, local turns are skipped, old files are pruned. Run: python tests/test_phrasebook.py"""
import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "phrasebook"))
import phrasebook as pb  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


class FakeHub:
    async def command(self, ctype, handler=None, **fields):
        if ctype == "assist_pipeline/pipeline/list":
            return {"pipelines": [{"id": "p1"}]}
        if ctype == "assist_pipeline/pipeline_debug/list":
            return {"pipeline_runs": [{"pipeline_run_id": "r1"}]}
        if ctype == "assist_pipeline/pipeline_debug/get":
            return {"events": [{"type": "intent-start", "data": {"conversation_id": "voice"}}]}
        return None


def ts(offset=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


async def main():
    out = Path(tempfile.mkdtemp()) / "macshare" / "phrasebook"
    book = pb.Phrasebook(FakeHub(), out, keep_days=90)
    book.claude_ids = {"conversation.claude"}

    # a voice request Claude solved with a home action
    for c in [{"role": "system", "content": "prompt", "created": ts(0)},
              {"role": "user", "content": "bedroom lights at forty percent", "created": ts(1)},
              {"role": "assistant", "agent_id": "conversation.claude", "created": ts(2),
               "tool_calls": [{"tool_name": "HassLightSet", "tool_args": {"area": "Bedroom", "brightness": 40}}]},
              {"role": "tool_result", "agent_id": "conversation.claude", "created": ts(3),
               "tool_result": {"speech": {}, "response_type": "action_done"}},
              {"role": "assistant", "agent_id": "conversation.claude", "content": "Done.", "created": ts(4)}]:
        await book.add("voice", c)
    # a request the hub handled locally
    for c in [{"role": "user", "content": "turn on the lights in the kitchen", "created": ts(5)},
              {"role": "assistant", "agent_id": "conversation.home_assistant", "content": "Turned on", "created": ts(6)}]:
        await book.add("voice", c)
    # an automation asking Claude a question, no actions
    for c in [{"role": "user", "content": "summarise the day", "created": ts(7)},
              {"role": "assistant", "agent_id": "conversation.claude", "content": "A quiet day.", "created": ts(8)}]:
        await book.add("auto", c)
    # the same content again (initial_state replay) must not duplicate
    await book.add("auto", {"role": "assistant", "agent_id": "conversation.claude", "content": "A quiet day.", "created": ts(8)})

    files = list(out.glob("requests-*.jsonl"))
    lines = [json.loads(l) for f in files for l in f.read_text().splitlines()]
    check("one daily file", len(files) == 1)
    check("two lines: the Claude requests only", len(lines) == 2)
    first = lines[0] if lines else {}
    check("words kept", first.get("request") == "bedroom lights at forty percent")
    check("action recorded with arguments", first.get("actions") == [{"tool": "HassLightSet", "args": {"area": "Bedroom", "brightness": 40}}])
    check("tool result recorded", "action_done" in (first.get("results") or [""])[0])
    check("reply recorded", first.get("reply") == "Done.")
    check("voice request marked as started by a person", first.get("started_by_person") is True)
    check("automation marked as not started by a person", len(lines) > 1 and lines[1]["started_by_person"] is False)
    check("local request not recorded", all("kitchen" not in l["request"] for l in lines))

    # history from before start is ignored
    old = pb.Phrasebook(FakeHub(), out, keep_days=90)
    old.claude_ids = {"conversation.claude"}
    for c in [{"role": "user", "content": "old request", "created": ts(-7200)},
              {"role": "assistant", "agent_id": "conversation.claude", "content": "old", "created": ts(-7199)}]:
        await old.add("x", c)
    check("history from before start ignored", old.written == 0)

    # pruning
    stale = out / f"requests-{(datetime.now() - timedelta(days=100)):%Y-%m-%d}.jsonl"
    stale.write_text("{}\n")
    keep = out / f"requests-{(datetime.now() - timedelta(days=10)):%Y-%m-%d}.jsonl"
    keep.write_text("{}\n")
    book.prune(out, datetime.now())
    check("files older than 90 days deleted", not stale.exists())
    check("newer files kept", keep.exists())

    # A write that fails is logged, not raised, and the next one works.
    blocked = Path(tempfile.mkdtemp()) / "blocked"
    blocked.write_text("a file where the folder should be")
    book2 = pb.Phrasebook(FakeHub(), blocked / "phrasebook", keep_days=90)
    book2.write(datetime.now(), {"request": "x"})
    check("a failing folder does not crash the app", book2.written == 0)

    # Folder setting: the old Mac default means the hub folder.
    check("folder: old Mac setting -> hub folder", pb.resolve_folder("macshare/phrasebook") == "phrasebook-hub")
    check("folder: empty -> hub folder", pb.resolve_folder("") == "phrasebook-hub")
    check("folder: hub setting kept", pb.resolve_folder("phrasebook-hub") == "phrasebook-hub")

    # Read page: days and one day's lines.
    from aiohttp.test_utils import TestClient, TestServer
    book.write(datetime.now(), {"request": "turn it up", "reply": "Done."})
    async with TestClient(TestServer(pb.make_app(out))) as c:
        r = await c.get("/api/days")
        days = await r.json()
        check("read page: lists the days with counts", r.status == 200 and days and days[-1]["requests"] >= 1)
        day = days[-1]["day"]
        r = await c.get(f"/api/day/{day}")
        body = await r.text()
        check("read page: one day's lines as JSON Lines", r.status == 200 and "turn it up" in body and all(json.loads(l) for l in body.splitlines()))
        r = await c.get("/api/day/2020-01-01")
        check("read page: unknown day is 404", r.status == 404)
        r = await c.get("/api/day/..%2F..%2Fetc%2Fpasswd")
        check("read page: path tricks are refused", r.status == 404)
        r = await c.get("/")
        check("read page: index lists days", r.status == 200 and day in await r.text())
        r = await c.delete("/api/day/..%2F..%2Fetc%2Fpasswd")
        check("forget: path tricks are refused", r.status == 404)
        r = await c.delete("/api/day/2020-01-01")
        check("forget: unknown day is 404", r.status == 404)
        r = await c.delete(f"/api/day/{day}")
        gone = not (out / f"requests-{day}.jsonl").exists()
        r2 = await c.get(f"/api/day/{day}")
        check("forget: deletes that day only, then it is gone", r.status == 200 and gone and r2.status == 404)

asyncio.run(main())
print(f"\n{'all phrasebook tests pass' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
