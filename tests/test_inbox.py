"""Inbox tests: sentences, saving, the phone note, results appearing, cancelling, journal events, web endpoints.
Run: python tests/test_inbox.py"""
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "inbox"))
import inbox as ib  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


class FakeHub:
    def __init__(self, broken=False):
        self.sent, self.broken = [], broken

    async def command(self, ctype, **f):
        if self.broken:
            raise ConnectionError("down")
        self.sent.append((ctype, f))

    def events(self):
        return [f["event_data"] for c, f in self.sent if c == "fire_event" and f["event_type"] == "allegra_journal"]


async def main():
    root = Path(tempfile.mkdtemp()) / "inbox"
    hub = FakeHub()
    q = ib.Queue(root, hub)

    # sentences
    for s, want in [("Allegra, remember this for a job: find a cheaper electricity tariff", "find a cheaper electricity tariff"),
                    ("remember this for a job, check if the loft insulation is worth it please", "check if the loft insulation is worth it"),
                    ("Save that as a job to compare two paper summaries", "compare two paper summaries"),
                    ("new job: tidy the music folder", "tidy the music folder"),
                    ("add renew the car insurance to the job inbox", "renew the car insurance"),
                    ("Remember this for a job. Summarise the boiler manual.", "Summarise the boiler manual")]:
        p = ib.parse(s)
        check(f"add: {s[:48]}", p == ("add", want))
    check("bare phrase asks for the job", ib.parse("Allegra, remember this for a job") == ("bare",))
    for s in ("remember this", "remember to buy milk", "add milk to the shopping list", "what time is it",
              "turn on the kitchen light", "remember that I like it warm", "tell me a joke", "that is a good job"):
        check(f"not for the inbox: {s}", ib.parse(s) is None)
    check("status", ib.parse("what jobs are waiting?") == ("status",) and ib.parse("do we have any jobs") == ("status",))
    check("one job", ib.parse("is job three done") == ("one", 3) and ib.parse("is job 12 done?") == ("one", 12))
    check("cancel", ib.parse("cancel the last job") == ("cancel", None) and ib.parse("cancel job 2") == ("cancel", 2))

    # saving
    r = await q.say("Allegra, remember this for a job: find a cheaper electricity tariff", by="sam")
    check("saved and answered in one line", r["handled"] and r["answer"] == "Saved as job 1." and r["job"] == "0001")
    job = json.loads((root / "pending" / "0001.json").read_text())
    check("file has text, time, who, status", job["text"] == "find a cheaper electricity tariff" and job["by"] == "sam"
          and job["status"] == "waiting" and job["created"].startswith("20"))
    check("result folder is ready for the worker", (root / "results" / "0001").is_dir())
    check("journal event", hub.events()[-1]["by"] == "inbox" and "saved job 1" in hub.events()[-1]["what"]
          and hub.events()[-1]["why"] == "")     # the job text never reaches the journal
    note = (root / "jobs.md").read_text()
    check("phone note lists it", "## Waiting (1)" in note and "**1** find a cheaper electricity tariff" in note)

    # dry mode saves nothing
    r = await q.say("remember this for a job: x", execute=False)
    check("dry run saves nothing", not r["handled"] and r["intent"] == "inbox-add" and len(q.jobs()) == 1)
    check("not about jobs -> not handled", (await q.say("what time is it")) == {"handled": False})

    # bare phrase, then the job
    t = [1000.0]
    r = await q.say("Allegra, remember this for a job", clock=lambda: t[0])
    check("bare phrase asks what the job is", r["answer"] == "Okay, what is the job?")
    r = await q.say("compare the two oven prices", clock=lambda: t[0] + 10)
    check("the next sentence is the job", r["answer"] == "Saved as job 2." and q.get(2)["text"] == "compare the two oven prices")
    await q.say("remember this for a job", clock=lambda: t[0])
    r = await q.say("compare something", clock=lambda: t[0] + 100)
    check("too late: not swallowed", r == {"handled": False})
    await q.say("remember this for a job", clock=lambda: t[0])
    r = await q.say("never mind", clock=lambda: t[0] + 5)
    check("never mind drops it", r["answer"] == "Okay, never mind." and len(q.jobs()) == 2)

    # status
    r = await q.say("what jobs are waiting")
    check("status counts", r["answer"].startswith("Jobs: 2 waiting"))
    check("one job status", (await q.say("is job 1 done"))["answer"] == "Job 1 is still waiting.")
    check("unknown job", "don't have" in (await q.say("is job 9 done"))["answer"])

    # worker: claim, result file, done
    got = await q.claim("0001", "claude-worker")
    check("claim", got["status"] == "working" and got["worker"] == "claude-worker" and await q.claim("0001") is None)
    check("status words", "being worked on" in (await q.say("is job one done"))["answer"])
    folder = root / "results" / "0001"
    (folder / "tariffs.md.part").write_text("half")
    check("a temp file is not a result", await q.scan(settle=0) == [])
    (folder / "tariffs.md").write_text("# Tariffs\nBest: X")
    check("a file still being written is not done yet", await q.scan(settle=60) == [])
    done = await q.scan(settle=0)
    check("result file finishes the job", len(done) == 1 and done[0]["status"] == "done" and done[0]["result"] == ["results/0001/tariffs.md"])
    check("job moved to done/", (root / "done" / "0001.json").exists() and not (root / "pending" / "0001.json").exists())
    check("done is announced", "job 1 is done" in hub.events()[-1]["what"])
    check("spoken status", "is done" in (await q.say("is job 1 done"))["answer"])
    note = (root / "jobs.md").read_text()
    check("note shows result", "results/0001/tariffs.md" in note and "## Waiting (1)" in note)

    # result by API-style call, cancel
    d = await q.finish("0002", "done", result_text="Ovens: A is cheaper")
    check("posted result becomes result.md", (root / "results" / "0002" / "result.md").read_text().startswith("Ovens") and d["status"] == "done")
    check("finishing twice does nothing", await q.finish("0002") is None)
    await q.say("remember this for a job: sort the photos")
    r = await q.say("cancel the last job")
    check("cancel last", r["answer"] == "Cancelled job 3." and q.get(3)["status"] == "cancelled")
    check("nothing left to cancel", "no open job" in (await q.say("cancel the last job"))["answer"])
    check("ids keep counting after finishing", (await q.add("next"))["id"] == "0004")
    check("empty inbox said plainly", ib.Queue(Path(tempfile.mkdtemp()) / "x").summary() == "The job inbox is empty.")

    # journal off / hub down never breaks saving
    q2 = ib.Queue(Path(tempfile.mkdtemp()) / "y", FakeHub(broken=True))
    check("hub down: still saved", (await q2.say("new job: still works"))["answer"] == "Saved as job 1.")
    q3 = ib.Queue(Path(tempfile.mkdtemp()) / "z", FakeHub(), journal=False)
    await q3.add("quiet")
    check("journal=false: no events", q3.hub.sent == [])
    # damaged file is skipped
    (root / "pending" / "0099.json").write_text("{not json")
    check("damaged job file is skipped", all(j["id"] != "0099" for j in q.jobs()))
    check("long text is clipped", len((await q.add("word " * 1000))["text"]) <= ib.MAX_TEXT)

    # web
    from aiohttp.test_utils import TestClient, TestServer
    q4 = ib.Queue(Path(tempfile.mkdtemp()) / "w", FakeHub())
    async with TestClient(TestServer(ib.make_app(q4))) as c:
        body = await (await c.post("/say", json={"text": "remember this for a job: web test"})).json()
        check("POST /say saves", body["answer"] == "Saved as job 1.")
        body = await (await c.post("/say", json={"text": "tell me a joke"})).json()
        check("POST /say ignores other sentences", body == {"handled": False})
        check("bad /say body -> 400", (await c.post("/say", data="nope")).status == 400)
        resp = await c.post("/api/jobs", json={"text": "from a script", "by": "script"})
        check("POST /api/jobs", resp.status == 201 and (await resp.json())["id"] == "0002")
        check("empty job -> 400", (await c.post("/api/jobs", json={"text": " "})).status == 400)
        jobs = await (await c.get("/api/jobs?status=waiting")).json()
        check("GET /api/jobs", [j["id"] for j in jobs] == ["0001", "0002"])
        check("bad status -> 400", (await c.get("/api/jobs?status=zzz")).status == 400)
        check("GET one", (await (await c.get("/api/jobs/0002")).json())["text"] == "from a script")
        check("unknown -> 404", (await c.get("/api/jobs/0077")).status == 404)
        resp = await c.post("/api/jobs/0001/claim", json={"worker": "w1"})
        check("claim", resp.status == 200 and (await resp.json())["status"] == "working")
        check("second claim -> 409", (await c.post("/api/jobs/0001/claim", json={})).status == 409)
        resp = await c.post("/api/jobs/0001/result", json={"text": "all done"})
        check("post result", resp.status == 200 and (await resp.json())["status"] == "done")
        check("result twice -> 409", (await c.post("/api/jobs/0001/result", json={"text": "again"})).status == 409)
        check("result without text -> 400", (await c.post("/api/jobs/0002/result", json={})).status == 400)
        check("cancel", (await c.post("/api/jobs/0002/cancel")).status == 200)
        check("index page", "from a script" in await (await c.get("/")).text())

    print(f"\n{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)


asyncio.run(main())
