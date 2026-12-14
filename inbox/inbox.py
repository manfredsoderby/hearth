"""Job inbox: "Allegra, remember this for a job" saves a request to a queue, a worker picks it up later and puts
the result in a folder.

Everything is plain files under /share/<folder> (default /share/allegra-inbox), so it can be read on a phone:

  jobs.md              the whole inbox as one note: waiting, working, done (rewritten on every change)
  pending/0007.json    one file per job that is waiting or being worked on: id, text, created, who, status
  results/0007/        the worker drops its result here (any file; a .md file is the note). When a file appears,
                       the job is done. Nothing else is needed.
  done/0007.json       the job after its result arrived (or after it was cancelled)

The worker can be a thread, a script or an AI model. It only has to do four things (see DOCS.md):
  1. read pending/*.json            (or GET /api/jobs?status=waiting)
  2. optionally claim a job         (POST /api/jobs/0007/claim)       so two workers do not take the same one
  3. do the job
  4. put the result in results/0007/ (or POST /api/jobs/0007/result {"text": "..."})

Other apps and the router use two endpoints:
  POST /say  {"text": "remember this for a job: find a cheaper tariff", "execute": true}
             -> {"handled": true, "answer": "Saved as job 7."}  or  {"handled": false} when it is not about jobs
  POST /api/jobs {"text": "...", "by": "sam"} -> the new job

Every change fires the `allegra_journal` event (by=inbox), so it shows up in the action journal.
"""
import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import aiohttp
from aiohttp import web

import work

log = logging.getLogger("inbox")

EVENT = "allegra_journal"
MAX_TEXT = 2000
IGNORED = (".", "~")                  # hidden and editor temp files are not results
TEMP_SUFFIXES = (".tmp", ".part", ".swp", ".crdownload")
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "eleven": 11, "twelve": 12}


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clip(text, limit=100):
    text = " ".join(str(text).replace("|", "/").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------------------------------------------
# Sentences
# ---------------------------------------------------------------------------------------------------
WAKE = re.compile(r"^\s*(?:hey |ok |okay )?allegra\b[\s,.:;-]*", re.I)
# "remember this for a job: X" / "save that as a job to X" / "new job: X" / "add X to the job inbox"
ADD = re.compile(
    r"^(?:please )?(?:remember|save|queue|note|keep|store|put|add)\s+(?:this|that|it)\s+(?:down\s+)?(?:for|as|in|to)\s+"
    r"(?:a|the|my|our)?\s*(?:job|jobs|job inbox|job queue|inbox)\b[\s,.:;-]*(?:to |that |about )?(?P<text>.*)$"
    r"|^(?:please )?(?:new|add a|add another|queue a|queue up a|log a)\s+job\b[\s,.:;-]*(?:to |that |about )?(?P<text2>.*)$"
    r"|^(?:please )?(?:add|put|queue)\s+(?P<text3>.+?)\s+(?:to|on|in|into)\s+(?:the |my |our )?(?:job inbox|job list|job queue|jobs)\s*$",
    re.I | re.S)
STATUS = re.compile(
    r"^(?:what|which) jobs (?:are|do (?:i|we) have)(?: still)?(?: waiting| open| pending| in the inbox| in the queue)?$"
    r"|^(?:what|which) jobs (?:are |have been )?(?:done|finished|ready|complete|completed)$"
    r"|^(?:what(?:'s| is)|read)(?: me)?(?: the| my| our)? (?:in the )?(?:job inbox|job list|job queue|jobs)$"
    r"|^(?:how many jobs|do (?:i|we) have any jobs|are there any jobs)(?: (?:are )?(?:waiting|open|pending|done|in the inbox))?$"
    r"|^(?:is|are) (?:my|our|the) jobs? (?:done|ready|finished|complete|completed)$"
    r"|^(?:any|are there any) (?:jobs|results)(?: (?:done|ready|waiting|back))?$", re.I)
ONE_JOB = re.compile(r"^(?:is|has|did) (?:job|the job) (?:number )?(?P<n>\w+)(?: (?:done|ready|finished|complete|completed|"
                     r"come back|come in))?$|^(?:status of|how is|how's) job (?:number )?(?P<n2>\w+)$", re.I)
CANCEL = re.compile(r"^(?:cancel|forget|delete|remove|drop|scratch) (?:the |that |my )?(?:last |latest |previous )?job"
                    r"(?: (?:number )?(?P<n>\w+))?$", re.I)
BARE = re.compile(r"^(?:please )?(?:remember|save|queue|note|keep|store|put|add)\s+(?:this|that|it)\s+(?:down\s+)?"
                  r"(?:for|as|in|to)\s+(?:a|the|my|our)?\s*(?:job|jobs|job inbox|job queue|inbox)\s*$|^(?:new|add a) job\s*$",
                  re.I)


def spoken_number(word):
    word = (word or "").strip().lower()
    if word.isdigit():
        return int(word)
    return NUMBER_WORDS.get(word)


def clean(text):
    """Politeness off the ends, first letter kept as spoken."""
    t = WAKE.sub("", text or "").strip()
    t = re.sub(r"[\s,.!?]*(please|thanks|thank you)?[\s,.!?]*$", "", t, flags=re.I).strip()
    return t


def parse(text):
    """-> ('add', job_text) | ('bare',) | ('status',) | ('one', n) | ('cancel', n|None) | None"""
    t = clean(text)
    if not t:
        return None
    if BARE.match(t):
        return ("bare",)
    m = ADD.match(t)
    if m:
        job = (m.group("text") or m.group("text2") or m.group("text3") or "").strip(" ,.:;-")
        return ("add", job) if job else ("bare",)
    plain = re.sub(r"[?!.,]+$", "", t).strip()
    if STATUS.match(plain):
        return ("status",)
    m = ONE_JOB.match(plain)
    if m:
        return ("one", spoken_number(m.group("n") or m.group("n2")))
    m = CANCEL.match(plain)
    if m:
        return ("cancel", spoken_number(m.group("n")))
    return None


# ---------------------------------------------------------------------------------------------------
# The queue: plain files
# ---------------------------------------------------------------------------------------------------
class Queue:
    def __init__(self, root, hub=None, journal=True, approval=False, names=(), private=work.PRIVATE_PHRASES,
                 blocked=work.BLOCKED_WORDS):
        self.approval, self.names, self.private, self.blocked = approval, set(names), private, blocked
        self.root = Path(root)
        self.hub, self.journal = hub, journal
        self.pending, self.results, self.done = (self.root / n for n in ("pending", "results", "done"))
        self.notes = self.root / "jobs.md"
        self.awaiting_until = 0.0         # "what is the job?" was asked, the next sentence is the job
        for d in (self.pending, self.results, self.done):
            d.mkdir(parents=True, exist_ok=True)

    # -- reading --------------------------------------------------------------------------------------
    @staticmethod
    def _read(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write(self, path, job):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def jobs(self, status=None):
        """All jobs, oldest first. status: waiting | working | done | cancelled | open (waiting+working) | None"""
        out = []
        for folder in (self.pending, self.done):
            for p in sorted(folder.glob("*.json")):
                job = self._read(p)
                if isinstance(job, dict) and job.get("id"):
                    out.append(job)
        out.sort(key=lambda j: j["id"])
        if status == "open":
            return [j for j in out if j.get("status") in ("waiting", "working")]
        return [j for j in out if status in (None, j.get("status"))]

    def get(self, ident):
        ident = f"{int(ident):04d}" if str(ident).isdigit() else str(ident)
        for folder in (self.pending, self.done):
            job = self._read(folder / f"{ident}.json")
            if job:
                return job
        return None

    def next_id(self):
        top = 0
        for folder in (self.pending, self.done, self.results):
            for p in folder.iterdir():
                m = re.match(r"(\d+)", p.name)
                top = max(top, int(m.group(1))) if m else top
        return f"{top + 1:04d}"

    def result_files(self, ident):
        folder = self.results / ident
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.iterdir()
                      if p.is_file() and not p.name.startswith(IGNORED) and not p.name.endswith(TEMP_SUFFIXES))

    # -- changing -------------------------------------------------------------------------------------
    async def add(self, text, by="voice"):
        text = " ".join(str(text).split())[:MAX_TEXT]
        if not text:
            raise ValueError("empty job")
        text = work.scrub(text, self.names, self.private, self.blocked)
        if text is None:
            raise ValueError("private")      # never stored, never logged
        if any(j["text"] == text for j in self.jobs("open") + self.jobs("proposed")):
            return next(j for j in self.jobs("open") + self.jobs("proposed") if j["text"] == text)
        job = {"id": self.next_id(), "text": text, "created": now_iso(), "by": by,
               "status": "proposed" if self.approval else "waiting"}
        self._write(self.pending / f"{job['id']}.json", job)
        (self.results / job["id"]).mkdir(exist_ok=True)
        self.write_notes()
        await self.tell(f"Inbox: saved job {int(job['id'])}", "")
        return job

    async def approve(self, ident):
        job = self.get(ident)
        if not job or job["status"] != "proposed":
            return None
        job.update(status="waiting", approved=now_iso())
        self._write(self.pending / f"{job['id']}.json", job)
        self.write_notes()
        await self.tell(f"Inbox: job {int(job['id'])} approved", "")
        return job

    async def claim(self, ident, worker="worker"):
        job = self.get(ident)
        if not job or job["status"] != "waiting":
            return None
        job.update(status="working", worker=str(worker)[:40], claimed=now_iso())
        self._write(self.pending / f"{job['id']}.json", job)
        self.write_notes()
        await self.tell(f"Inbox: job {int(job['id'])} picked up", f"by {job['worker']}")
        return job

    async def finish(self, ident, status="done", result_text=None):
        """Move a job to done/. Called when a result file appears, when a worker posts a result, or on cancel."""
        job = self.get(ident)
        if not job or job["status"] in ("done", "cancelled"):
            return None
        if result_text:
            folder = self.results / job["id"]
            folder.mkdir(exist_ok=True)
            tmp = folder / "result.md.tmp"
            tmp.write_text(result_text, encoding="utf-8")
            tmp.replace(folder / "result.md")
        files = [p.name for p in self.result_files(job["id"])]
        job.update(status=status, finished=now_iso(), result=[f"results/{job['id']}/{n}" for n in files])
        self._write(self.done / f"{job['id']}.json", job)
        try:
            (self.pending / f"{job['id']}.json").unlink()
        except OSError:
            pass
        self.write_notes()
        if status == "done":
            await self.tell(f"Inbox: job {int(job['id'])} is done", "")
        else:
            await self.tell(f"Inbox: job {int(job['id'])} cancelled", "")
        return job

    async def scan(self, settle=3.0, clock=time.time):
        """A result file that has stopped changing for `settle` seconds finishes its job."""
        finished = []
        for job in self.jobs("open"):
            files = self.result_files(job["id"])
            if not files:
                continue
            try:
                newest = max(p.stat().st_mtime for p in files)
            except OSError:
                continue
            if clock() - newest >= settle:
                finished.append(await self.finish(job["id"]))
        return [j for j in finished if j]

    # -- the phone note -------------------------------------------------------------------------------
    def write_notes(self):
        lines = ["# Job inbox", "", f"_Updated {datetime.now():%Y-%m-%d %H:%M}._", ""]
        for title, status in (("Needs your approval", "proposed"), ("Waiting", "waiting"), ("Being worked on", "working")):
            items = self.jobs(status)
            lines.append(f"## {title} ({len(items)})")
            lines += [f"- **{int(j['id'])}** {j['text']}  _({j['created'][:16].replace('T', ' ')}, {j.get('by', '?')})_"
                      for j in items] or ["- nothing"]
            lines.append("")
        done = [j for j in self.jobs() if j["status"] in ("done", "cancelled")][::-1][:30]
        lines.append(f"## Done and cancelled (newest {len(done)})")
        for j in done:
            tail = "cancelled" if j["status"] == "cancelled" else "done: " + (", ".join(j.get("result") or []) or "no file")
            lines.append(f"- **{int(j['id'])}** {j['text']}  _({tail})_")
            for p in self.result_files(j["id"]):
                if p.suffix == ".md":
                    body = p.read_text(encoding="utf-8", errors="replace")[:1500]
                    lines += ["  > " + line for line in body.splitlines() if line.strip()]
        if not done:
            lines.append("- nothing yet")
        try:
            tmp = self.notes.with_suffix(".tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(self.notes)
        except OSError as e:
            log.warning("Could not write %s: %s", self.notes, e)

    def news(self):
        ask, waiting, done = (len(self.jobs(s)) for s in ("proposed", "waiting", "done"))
        return f"{ask} waiting for your approval, {waiting} waiting for Claude, {done} answered. The list is in the jobs note."

    async def tell(self, what, why):
        log.info("%s (%s)", what, why)
        if not self.journal or self.hub is None:
            return
        try:
            await self.hub.command("fire_event", event_type=EVENT, event_data={"by": "inbox", "what": what, "why": why})
        except Exception as e:
            log.warning("Could not tell the journal: %s", e)

    # -- sentences ------------------------------------------------------------------------------------
    async def say(self, text, execute=True, by="voice", wait=30, clock=time.time):
        """Handle one sentence. Returns {"handled": bool, "answer": ..., "intent": ...}"""
        parsed = parse(text)
        waiting = clock() < self.awaiting_until
        if parsed is None and waiting and clean(text):
            if re.sub(r"[^a-z ]", "", clean(text).lower()) in ("never mind", "nevermind", "cancel", "nothing", "forget it", "no"):
                self.awaiting_until = 0.0
                return {"handled": True, "intent": "inbox-ask", "answer": "Okay, never mind.", "reason": "dropped the job"}
            parsed = ("add", clean(text))          # the answer to "What is the job?"
        if parsed is None:
            return {"handled": False}
        kind = parsed[0]
        if kind == "bare":
            if execute:
                self.awaiting_until = clock() + wait
            return {"handled": True, "intent": "inbox-ask", "answer": "Okay, what is the job?",
                    "reason": "asked for the job text"}
        self.awaiting_until = 0.0 if execute else self.awaiting_until
        if kind == "add":
            if not execute:
                return {"handled": False, "intent": "inbox-add", "reason": "would save a job (not executed)"}
            try:
                job = await self.add(parsed[1], by)
            except ValueError:
                return {"handled": True, "intent": "inbox-add", "answer": "That sounds private, so I did not save it.",
                        "reason": "private"}
            return {"handled": True, "intent": "inbox-add", "answer": f"Saved as job {int(job['id'])}.",
                    "reason": f"saved job {int(job['id'])}", "job": job["id"]}
        if kind == "status":
            return {"handled": True, "intent": "inbox-status", "answer": self.summary(), "reason": "counted the inbox"}
        if kind == "one":
            job = self.get(parsed[1]) if parsed[1] else None
            if not job:
                return {"handled": True, "intent": "inbox-status", "answer": "I don't have a job with that number.",
                        "reason": "unknown job number"}
            return {"handled": True, "intent": "inbox-status", "answer": self.describe(job), "reason": "looked up a job"}
        if kind == "cancel":
            job = self.get(parsed[1]) if parsed[1] else (self.jobs("open") or [None])[-1]
            if not job or job["status"] not in ("waiting", "working"):
                return {"handled": True, "intent": "inbox-cancel", "answer": "There is no open job to cancel.",
                        "reason": "nothing to cancel"}
            if not execute:
                return {"handled": False, "intent": "inbox-cancel", "reason": "would cancel a job (not executed)"}
            await self.finish(job["id"], "cancelled")
            return {"handled": True, "intent": "inbox-cancel", "answer": f"Cancelled job {int(job['id'])}.",
                    "reason": f"cancelled job {int(job['id'])}"}
        return {"handled": False}

    def summary(self):
        waiting, working = len(self.jobs("waiting")), len(self.jobs("working"))
        parts = []
        if waiting:
            parts.append(f"{waiting} waiting")
        if working:
            parts.append(f"{working} being worked on")
        total_done = len(self.jobs("done"))
        if total_done:
            parts.append(f"{total_done} done")
        return ("Jobs: " + ", ".join(parts) + ". The list is in the jobs note.") if parts else "The job inbox is empty."

    def describe(self, job):
        n = int(job["id"])
        return {"waiting": f"Job {n} is still waiting.", "working": f"Job {n} is being worked on.",
                "done": f"Job {n} is done. The result is in the results folder.",
                "cancelled": f"Job {n} was cancelled."}.get(job["status"], f"Job {n} is {job['status']}.")


# ---------------------------------------------------------------------------------------------------
# Hub plumbing (same websocket class as Journal and Router)
# ---------------------------------------------------------------------------------------------------
class Hub:
    """One websocket to Home Assistant: commands and subscriptions."""

    def __init__(self, session, token, ws_url):
        self.session, self.token, self.ws_url = session, token, ws_url
        self.ws = None
        self.msg_id = 0
        self.pending = {}
        self.handlers = {}
        self.reader = None

    async def connect(self):
        self.ws = await self.session.ws_connect(self.ws_url, heartbeat=30)
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_required":
            raise ConnectionError("unexpected greeting")
        await self.ws.send_json({"type": "auth", "access_token": self.token})
        if (await self.ws.receive_json(timeout=10)).get("type") != "auth_ok":
            raise ConnectionError("Home Assistant refused the app's token")
        self.pending, self.handlers = {}, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        try:
            async for msg in self.ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                for item in data if isinstance(data, list) else [data]:
                    mid = item.get("id")
                    if item.get("type") == "result" and mid in self.pending:
                        self.pending.pop(mid).set_result(item)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed"))
            self.pending = {}

    async def command(self, ctype, handler=None, **fields):
        if self.ws is None or self.ws.closed:
            raise ConnectionError("not connected to Home Assistant")
        self.msg_id += 1
        mid = self.msg_id
        fut = asyncio.get_running_loop().create_future()
        self.pending[mid] = fut
        await self.ws.send_json({"id": mid, "type": ctype, **fields})
        res = await asyncio.wait_for(fut, 30)
        if not res.get("success"):
            raise RuntimeError(f"{ctype}: {(res.get('error') or {}).get('message')}")
        return res.get("result")

    async def wait_closed(self):
        if self.reader:
            await self.reader

    async def close(self):
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()


# ---------------------------------------------------------------------------------------------------
# Web: /say for the router and HA, /api/jobs for workers
# ---------------------------------------------------------------------------------------------------
def make_app(queue, wait=30):
    async def body_of(request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise TypeError
            return body
        except (ValueError, TypeError):
            raise web.HTTPBadRequest(text="send a JSON object")

    async def say(request):
        body = await body_of(request)
        if not isinstance(body.get("text"), str):
            raise web.HTTPBadRequest(text='send JSON like {"text": "remember this for a job: ..."}')
        res = await queue.say(body["text"], execute=body.get("execute", True) is not False,
                              by=str(body.get("by") or "voice")[:40], wait=wait)
        return web.json_response(res)

    async def add(request):
        body = await body_of(request)
        try:
            job = await queue.add(str(body.get("text", "")), str(body.get("by") or "api")[:40])
        except ValueError:
            raise web.HTTPBadRequest(text='send JSON like {"text": "find a cheaper tariff"} (private text is refused)')
        return web.json_response(job, status=201)

    async def listing(request):
        status = request.query.get("status")
        if status not in (None, "", "proposed", "waiting", "working", "done", "cancelled", "open"):
            raise web.HTTPBadRequest(text="status: waiting, working, done, cancelled or open")
        return web.json_response(queue.jobs(status or None))

    def job_or_404(request):
        job = queue.get(request.match_info["id"])
        if not job:
            raise web.HTTPNotFound(text="no such job")
        return job

    async def one(request):
        return web.json_response(job_or_404(request))

    async def claim(request):
        job = job_or_404(request)
        body = await request.json() if request.can_read_body else {}
        got = await queue.claim(job["id"], (body or {}).get("worker", "worker"))
        if not got:
            raise web.HTTPConflict(text="that job is not waiting")
        return web.json_response(got)

    async def result(request):
        job = job_or_404(request)
        body = await body_of(request)
        if not isinstance(body.get("text"), str) or not body["text"].strip():
            raise web.HTTPBadRequest(text='send JSON like {"text": "the result"}')
        done = await queue.finish(job["id"], "done", result_text=body["text"])
        if not done:
            raise web.HTTPConflict(text="that job is already finished")
        return web.json_response(done)

    async def cancel(request):
        job = job_or_404(request)
        done = await queue.finish(job["id"], "cancelled")
        if not done:
            raise web.HTTPConflict(text="that job is already finished")
        return web.json_response(done)

    async def decide(request):
        job = job_or_404(request)
        if request.match_info["verb"] == "approve":
            await queue.approve(job["id"])
        else:
            await queue.finish(job["id"], "cancelled")
        raise web.HTTPSeeOther("../../")

    async def index(request):
        from html import escape
        def buttons(j):
            if j["status"] != "proposed":
                return ""
            return "".join(f'<form method="post" action="jobs/{j["id"]}/{v}" style="display:inline">'
                           f'<button>{v}</button></form> ' for v in ("approve", "drop"))
        rows = "".join(f"<tr><td>{int(j['id'])}</td><td>{escape(j['status'])}</td><td>{escape(j['text'])}</td>"
                       f"<td>{buttons(j)}</td></tr>" for j in queue.jobs()[::-1][:50])
        return web.Response(text=f"<h3>Job inbox</h3><p>{len(queue.jobs('open'))} open.</p>"
                                 f"<table>{rows or '<tr><td>nothing yet</td></tr>'}</table>", content_type="text/html")

    app = web.Application()
    app.add_routes([web.get("/", index), web.post("/say", say), web.post("/api/say", say),
                    web.post("/api/jobs", add), web.get("/api/jobs", listing), web.get("/api/jobs/{id}", one),
                    web.post("/api/jobs/{id}/claim", claim), web.post("/api/jobs/{id}/result", result),
                    web.post("/api/jobs/{id}/cancel", cancel),
                    web.post("/jobs/{id}/{verb:approve|drop}", decide)])
    return app


async def amain():
    share = Path(os.environ.get("SHARE_ROOT", "/share"))
    folder = (os.environ.get("INBOX_FOLDER") or "allegra-inbox").strip().strip("/")
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    async with aiohttp.ClientSession() as session:
        hub = Hub(session, token, os.environ.get("HA_WS", "ws://supervisor/core/websocket"))
        queue = Queue(share / folder, hub, journal=os.environ.get("JOURNAL", "true") == "true", approval=True,
                      names=work.words_list(os.environ.get("NAMES")),
                      blocked=os.environ.get("BLOCKED_WORDS") or work.BLOCKED_WORDS)
        queue.write_notes()
        runner = web.AppRunner(make_app(queue, wait=int(os.environ.get("WAIT_SECONDS") or 30)))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("INGRESS_PORT", "8099"))).start()
        scan_every = float(os.environ.get("SCAN_SECONDS") or 5)

        async def scanner():
            while True:
                try:
                    await queue.scan()
                except Exception as e:
                    log.warning("Scan failed: %s", e)
                await asyncio.sleep(scan_every)

        asyncio.create_task(scanner())
        async def publish(news):
            url = os.environ.get("HA_API", "http://supervisor/core/api") + "/states/sensor.allegra_inbox"
            async with session.post(url, headers={"Authorization": f"Bearer {token}"},
                                    json={"state": str(len(queue.jobs("proposed"))), "attributes": {"news": news}}) as r:
                await r.read()

        worker = work.Worker(queue, hub, capture=os.environ.get("CAPTURE", "true") == "true",
                             report_cost=os.environ.get("REPORT_COST") == "true", parse=parse, publisher=publish)

        async def working():
            while hub.ws is None or hub.ws.closed:
                await asyncio.sleep(2)
            await worker.run(scan_every)

        asyncio.create_task(working())
        delay = 5
        while True:
            try:
                await hub.connect()
                log.info("Connected; inbox is %s", queue.root)
                delay = 5
                await hub.wait_closed()
            except Exception as e:
                log.warning("Connection lost (%s); retrying in %d s", e, delay)
            await hub.close()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())


if __name__ == "__main__":
    main()
