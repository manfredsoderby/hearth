"""Supervised handoff: scrubbing, approval, failure capture and the worker."""
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "inbox"))
import inbox  # noqa: E402
import work  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name)


def run(words, code=None, rid="r1"):
    return rid, [{"type": "intent-start", "data": {"intent_input": words}},
                 {"type": "intent-end", "data": {"intent_output": {"response": {
                     "response_type": "error" if code else "action_done", "data": {"code": code}}}}},
                 {"type": "run-end"}]


class Hub:
    def __init__(self):
        self.runs, self.calls, self.budget = {}, [], "0.01"

    async def command(self, ctype, **f):
        if ctype == "assist_pipeline/pipeline/list":
            return {"pipelines": [{"id": "p"}]}
        if ctype == "assist_pipeline/pipeline_debug/list":
            return {"pipeline_runs": [{"pipeline_run_id": r, "timestamp": "2030-01-01T00:00:00+00:00"} for r in self.runs]}
        if ctype == "assist_pipeline/pipeline_debug/get":
            return {"events": self.runs[f["pipeline_run_id"]]}
        if ctype == "get_states":
            return [{"entity_id": "person.a", "attributes": {"friendly_name": "Robin Ek"}, "state": "home"},
                    {"entity_id": work.BUDGET, "state": self.budget}, {"entity_id": "ai_task.claude_ai_task", "state": "x"}]
        if ctype == "call_service":
            self.calls.append(f["service_data"])
            return {"response": {"data": "What went wrong: x. Proposed fix: y."}}
        return None


async def main():
    s = work.scrub("call Robin on +46 70 123 45 67 or mail a@b.se at 192.168.1.4", {"Robin"})
    check("identifiers are replaced", s == "call [person] on [number] or mail [email] at [address]")
    check("a private phrase is refused", work.scrub("note that the gift is here") is None)
    check("a blocked word is refused", work.scrub("remind me what the doctor said") is None)

    hub = Hub()
    q = inbox.Queue(Path(tempfile.mkdtemp()) / "in", hub, approval=True)
    w = work.Worker(q, hub, now=0, parse=inbox.parse)
    await w.load_names()
    hub.runs = dict([run("turn on Robin's lamp", "no_intent_match")])
    await w.read_runs()
    job = q.jobs("proposed")
    check("a failed request is proposed, scrubbed", len(job) == 1 and "[person] lamp" in job[0]["text"])
    hub.runs.update([run("password is hunter2", "no_intent_match", "r2")])
    await w.read_runs()
    check("a private failure is not stored", len(q.jobs()) == 1
          and not any("hunter2" in p.read_text() for p in q.root.rglob("*") if p.is_file()))
    await w.work_one()
    check("nothing is sent before approval", not hub.calls)
    await q.approve(job[0]["id"])
    hub.budget = "0.001"
    await w.work_one()
    check("waits while the budget is low", not hub.calls and len(q.jobs("waiting")) == 1)
    hub.budget = "0.01"
    await w.work_one()
    check("approved job goes to Claude", len(hub.calls) == 1 and "[person]" in hub.calls[0]["instructions"])
    check("the answer is in the jobs note", "Proposed fix" in q.notes.read_text() and len(q.jobs("done")) == 1)
    hub.runs.update([run("make it cosy", None, "r3"), run("send that to Claude", None, "r4"),
                     run("remember this for a job: fix the hall lamp", None, "r5")])
    await w.read_runs()
    texts = [j["text"] for j in q.jobs("proposed")]
    check("'send that to Claude' proposes the last request", any("make it cosy" in t for t in texts))
    check("a spoken job is proposed", "fix the hall lamp" in texts)
    seen = []

    async def publisher(news):
        seen.append(news)

    w.publisher = publisher
    loop = asyncio.create_task(w.run(every=0.01))
    await asyncio.sleep(0.1)
    loop.cancel()
    check("the running loop gets through a whole pass", bool(seen))
    print(f"\n{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)


asyncio.run(main())
