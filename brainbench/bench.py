"""Brain bench: how fast, and how well, small language models run on this hub. Changes nothing in the house.

For each model: download once, start llama.cpp, then measure
  - the wait before the first word, with the fixed instructions read from scratch and with them kept cached,
  - words coming out (tokens per second),
  - the same while Vera speaks and Whisper listens in a loop,
  - how often it picks the right intent on the test phrases,
  - a few open chat answers, for a person to read.
"""
import asyncio
import csv
import html
import json
import os
import shutil
import statistics
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

env = os.environ.get
DATA = Path(env("BB_DATA", "/data"))
HERE = Path(__file__).parent
SERVER = env("BB_SERVER", "llama-server")
PORT = 8080
THREADS = int(env("BB_THREADS", "5"))
REPEATS = int(env("BB_REPEATS", "5"))
MODELS = [  # (name, Hugging Face repo, quantisation)
    ("Qwen3.5 4B", "unsloth/Qwen3.5-4B-GGUF", "Q4_K_M"),
    ("Qwen3.5 2B", "unsloth/Qwen3.5-2B-GGUF", "Q4_K_M"),
    ("Phi-4 mini", "unsloth/Phi-4-mini-instruct-GGUF", "Q4_K_M"),
]
EXTRA = env("BB_SERVER_ARGS", "").split()  # e.g. "--device none" to keep a Mac on its CPU
INTENTS = ["LIGHT_ON", "LIGHT_OFF", "LIGHT_DIM", "LIGHT_TIMED", "TIMER_SET", "MUSIC_PLAY", "MUSIC_RESUME",
           "MUSIC_PAUSE", "MUSIC_QUERY", "TV_APP", "CLAUDE", "SLEEP", "NONE"]
SCHEMA = {"type": "object", "properties": {"intent": {"type": "string", "enum": INTENTS}},
          "required": ["intent"], "additionalProperties": False}
RULES = """You are Allegra, the voice assistant of a small flat. You understand one spoken request at a time.
Speech recognition may mishear words. Choose the intent that fits best.
LIGHT_ON turn lights on. LIGHT_OFF turn lights off. LIGHT_DIM change brightness. LIGHT_TIMED light on for a set time.
TIMER_SET start a timer. MUSIC_PLAY start music. MUSIC_RESUME continue paused music. MUSIC_PAUSE pause or stop music.
MUSIC_QUERY ask what is playing. TV_APP open something on the TV. CLAUDE a question or task needing knowledge,
weather or news. SLEEP stop listening. NONE noise, thanks, yes or no.
"""
# Made-up home description: makes the fixed instructions about as long as a real one (the real one is ~6,000 characters)
HOME = "".join(
    f"Device {i}: the {kind} in the {room}. It can be switched on and off by voice; say its room to pick it.\n"
    for i, (room, kind) in enumerate(((r, k) for r in ("living room", "kitchen", "bedroom", "hallway", "bathroom")
                                      for k in ("ceiling light", "floor lamp", "table lamp", "speaker", "plug",
                                                "sensor", "window contact", "radiator")), 1))
SYSTEM = RULES + HOME
SPEED_ASKS = ["Could you turn on the kitchen light please?", "What song is this?", "Set a timer for ten minutes.",
              "Tell me in three sentences why the sky is blue.", "Dim the bedroom lamp a little."]
CHAT_ASKS = ["Tell me a short joke.", "What is the capital of Australia?", "I had a long day. Say something nice."]

state = {"busy": False, "log": [], "report": None}


def log(message):
    line = time.strftime("%H:%M:%S ") + message
    state["log"] = state["log"][-60:] + [line]
    print(line, flush=True)


def meminfo():
    if not Path("/proc/meminfo").exists():  # a Mac: only the total is read, the free-memory check is skipped
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
        return {"MemTotal": total, "MemAvailable": total}
    fields = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return {k: int(fields[k].split()[0]) / 1024 / 1024 for k in ("MemTotal", "MemAvailable")}  # GB


def fetch(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "brain-bench"}), timeout=timeout)


def download(repo, quant):
    files = json.load(fetch(f"https://huggingface.co/api/models/{repo}/tree/main"))
    match = [f for f in files if f["path"].lower().endswith(f"{quant}.gguf".lower())]
    if len(match) != 1:
        raise RuntimeError(f"expected one {quant} file in {repo}, found {[f['path'] for f in match]}")
    name, size = match[0]["path"], match[0]["size"]
    target = DATA / "models" / name
    if target.exists() and target.stat().st_size == size:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target.parent).free < size + 5e9:
        raise RuntimeError("not enough free disk")
    log(f"downloading {name} ({size / 1e9:.1f} GB)")
    part = target.with_suffix(".part")
    with fetch(f"https://huggingface.co/{repo}/resolve/main/{name}") as r, part.open("wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    if part.stat().st_size != size:
        raise RuntimeError("download is incomplete")
    part.rename(target)
    return target


def ask(user, system=SYSTEM, cache=True, max_tokens=80, schema=None):
    """One streamed request. Returns the text, the wait before the first word and llama.cpp's own timings."""
    body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0, "stream": True, "cache_prompt": cache,
            "timings_per_token": True}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "r", "schema": schema}}
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    began, first, text, timings = time.perf_counter(), None, "", {}
    with urllib.request.urlopen(request, timeout=600) as response:
        for line in response:
            if not line.startswith(b"data: ") or line.strip() == b"data: [DONE]":
                continue
            chunk = json.loads(line[6:])
            if "error" in chunk:
                raise RuntimeError(str(chunk["error"]))
            timings = chunk.get("timings") or timings
            delta = (chunk.get("choices") or [{}])[0].get("delta", {})
            piece = delta.get("content") or ""
            if first is None and (piece or delta.get("reasoning_content")):
                first = time.perf_counter() - began
            text += piece
    return text, first if first is not None else time.perf_counter() - began, timings


def speed(cache):
    """Median wait and tokens per second over the fixed requests."""
    if cache:
        ask("Hello.", max_tokens=1)  # reads the instructions once
    waits, rates, read = [], [], []
    for i in range(REPEATS):
        _, wait, t = ask(SPEED_ASKS[i % len(SPEED_ASKS)], cache=cache)
        waits.append(wait)
        read.append(t.get("prompt_n", 0))
        if t.get("predicted_n", 0) >= 5:  # a very short answer says nothing about speed
            rates.append(t["predicted_per_second"])
    return {"first_word_s": round(statistics.median(waits), 2),
            "tokens_per_s": round(statistics.median(rates), 1) if rates else None,
            "tokens_read": int(statistics.median(read))}


class Load(threading.Thread):
    """Keeps Vera speaking and Whisper transcribing what she said, to take CPU and memory bandwidth."""

    def __init__(self, vera_uri, stt_uri):
        super().__init__(daemon=True)
        self.vera_uri, self.stt_uri = vera_uri, stt_uri
        self.stop = threading.Event()
        self.rounds, self.error = 0, None
        self.first_sound, self.times_real = [], []  # how Vera herself is doing while the model works

    def run(self):
        try:
            asyncio.run(self.loop())
        except Exception as e:  # reported in the results: a silent failure would fake a good number
            self.error = repr(e)

    async def loop(self):
        from wyoming.asr import Transcribe, Transcript
        from wyoming.audio import AudioChunk, AudioStart, AudioStop
        from wyoming.client import AsyncClient
        from wyoming.tts import Synthesize

        while not self.stop.is_set():
            chunks, began = [], time.perf_counter()
            first = None
            async with AsyncClient.from_uri(self.vera_uri) as vera:
                await vera.write_event(Synthesize(text="This is a test sentence, spoken to keep the hub busy.").event())
                while True:
                    event = await asyncio.wait_for(vera.read_event(), 60)
                    if event is None or AudioStop.is_type(event.type):
                        break
                    if AudioChunk.is_type(event.type):
                        first = first or time.perf_counter() - began
                        chunks.append(AudioChunk.from_event(event))
            if not chunks:
                raise RuntimeError("Vera sent no audio")
            c = chunks[0]
            sound = sum(len(x.audio) for x in chunks) / (c.rate * c.width * c.channels)
            self.first_sound.append(first)
            self.times_real.append(sound / (time.perf_counter() - began))
            async with AsyncClient.from_uri(self.stt_uri) as stt:
                await stt.write_event(Transcribe(language="en").event())
                await stt.write_event(AudioStart(c.rate, c.width, c.channels).event())
                for chunk in chunks:
                    await stt.write_event(chunk.event())
                await stt.write_event(AudioStop().event())
                while True:
                    event = await asyncio.wait_for(stt.read_event(), 60)
                    if event is None:
                        raise RuntimeError("speech-to-text closed without words")
                    if Transcript.is_type(event.type):
                        break
            self.rounds += 1


def accuracy():
    rows = list(csv.DictReader((HERE / "testset.tsv").open(), delimiter="\t", quoting=csv.QUOTE_NONE))
    right, misses, seconds = 0, [], []
    for row in rows:
        began = time.perf_counter()
        text, _, _ = ask(row["text"], max_tokens=20, schema=SCHEMA)
        seconds.append(time.perf_counter() - began)
        try:
            got = json.loads(text)["intent"]
        except (ValueError, KeyError, TypeError):
            got = "unreadable"
        right += got == row["intent"]
        if got != row["intent"]:
            misses.append([row["text"], row["intent"], got])
    return {"right": right, "of": len(rows), "median_s": round(statistics.median(seconds), 2), "misses": misses}


def parse_cores(text):
    """"0-3" or "0,2,4" -> a set of core numbers; empty -> no pinning."""
    cores = set()
    for part in filter(None, (p.strip() for p in text.split(","))):
        low, _, high = part.partition("-")
        cores.update(range(int(low), int(high or low) + 1))
    return cores


def busy_test(result, key):
    """Speed of the model and of Vera while both work. Stored only if the load really ran."""
    load = Load(env("BB_VERA_URI", "tcp://2cc80adb-vera:10210"), env("BB_STT_URI", "tcp://core-whisper:10300"))
    load.start()
    deadline = time.time() + 90
    while load.rounds == 0 and load.error is None and time.time() < deadline:
        time.sleep(0.2)
    measured = speed(cache=True) if load.rounds else None
    load.stop.set()
    load.join(180)
    if load.error or not measured:  # not a valid busy measurement
        result["busy_error"] = load.error or "no full speak-and-listen round in 90 s"
        return
    measured["vera_first_sound_s"] = round(statistics.median(load.first_sound), 2)
    measured["vera_times_real"] = round(statistics.median(load.times_real), 1)
    result[key] = measured


def bench_model(name, repo, quant):
    path = download(repo, quant)
    size = path.stat().st_size / 1e9
    free = meminfo()["MemAvailable"]
    if free < size + 2:
        raise RuntimeError(f"only {free:.1f} GB memory free, needs about {size + 2:.1f}; skipped")
    log(f"starting {name}")
    with (DATA / "llama.log").open("w") as out:
        server = subprocess.Popen([SERVER, "-m", str(path), "--host", "127.0.0.1", "--port", str(PORT),
                                   "-t", str(THREADS), "-c", "8192", "-np", "1", "--jinja", "--reasoning", "off",
                                   # Some templates force a "thinking" preamble that "off" does not stop; a budget of 0 ends it at once
                                   "--reasoning-budget", "0",
                                   # A small work batch puts llama.cpp's cache checkpoint close to the end of the prompt. Without it,
                                   # hybrid models such as LFM2.5 re-read about 500 tokens of the instructions on every request.
                                   "-ub", "64", *EXTRA],
                                  stdout=out, stderr=subprocess.STDOUT)
    try:
        for _ in range(600):
            if server.poll() is not None:
                raise RuntimeError("llama.cpp stopped: " + (DATA / "llama.log").read_text()[-600:])
            try:
                fetch(f"http://127.0.0.1:{PORT}/health", 2).close()
                break
            except OSError:
                time.sleep(1)
        else:
            raise RuntimeError("llama.cpp did not start in 10 minutes")
        result = {"file_gb": round(size, 2), "memory_used_gb": round(free - meminfo()["MemAvailable"], 1)}
        log(f"{name}: speed, hub quiet")
        result["quiet_fresh"] = speed(cache=False)
        result["quiet_cached"] = speed(cache=True)
        if env("BB_BUSY_TEST", "true") == "true":
            log(f"{name}: speed while Vera and Whisper work")
            busy_test(result, "busy_cached")
            cores = parse_cores(env("BB_MODEL_CORES", ""))
            if cores and hasattr(os, "sched_setaffinity"):
                log(f"{name}: the same with the model kept on cores {sorted(cores)}")
                for thread in os.listdir(f"/proc/{server.pid}/task"):
                    os.sched_setaffinity(int(thread), cores)
                busy_test(result, "busy_pinned")
                for thread in os.listdir(f"/proc/{server.pid}/task"):
                    os.sched_setaffinity(int(thread), os.sched_getaffinity(0))
        if env("BB_ACCURACY", "true") == "true":
            log(f"{name}: understanding test")
            result["intents"] = accuracy()
        result["chat"] = [[q, ask(q, system="You are Allegra, a warm, brief voice assistant.")[0]] for q in CHAT_ASKS]
        return result
    finally:
        server.terminate()
        try:
            server.wait(30)
        except subprocess.TimeoutExpired:
            server.kill()


def run_all():
    try:
        report = {"when": time.strftime("%Y-%m-%d %H:%M"), "memory_total_gb": round(meminfo()["MemTotal"], 1),
                  "threads": THREADS, "models": {}}
        for name, repo, quant in MODELS:
            try:
                report["models"][name] = bench_model(name, repo, quant)
            except Exception as e:  # one model failing must not lose the others
                log(f"{name} failed: {e}")
                report["models"][name] = {"error": str(e)}
            state["report"] = report
            (DATA / f"results-{int(report['memory_total_gb'])}gb.json").write_text(json.dumps(report, indent=1))
        log("done")
    finally:
        state["busy"] = False


def page():
    report = state["report"]
    rows = ""
    for name, m in (report or {}).get("models", {}).items():
        if "error" in m:
            rows += f"<tr><td>{html.escape(name)}<td colspan=6>{html.escape(m['error'])}"
            continue
        cell = lambda k: (f"{m[k]['first_word_s']} s, {m[k]['tokens_per_s']} tok/s"
                          + (f"; Vera {m[k]['vera_times_real']}x real time" if "vera_times_real" in m[k] else "") if k in m
                          else html.escape(m.get("busy_error", "-")))
        intents = m.get("intents")
        rows += (f"<tr><td>{html.escape(name)}<td>{cell('quiet_fresh')}<td>{cell('quiet_cached')}"
                 f"<td>{cell('busy_cached')}<td>{cell('busy_pinned')}<td>{str(intents['right']) + '/' + str(intents['of']) if intents else '-'}"
                 f"<td>{m['memory_used_gb']} GB")
    chat = "".join(f"<h3>{html.escape(n)}</h3>" + "".join(f"<p><b>{html.escape(q)}</b><br>{html.escape(a)}" for q, a in m["chat"])
                   for n, m in (report or {}).get("models", {}).items() if "chat" in m)
    return f"""<!doctype html><meta charset=utf-8><title>Brain bench</title>
<style>body{{font:16px sans-serif;margin:24px}}td,th{{border:1px solid #999;padding:6px 10px;text-align:left}}table{{border-collapse:collapse}}</style>
<h1>Brain bench</h1><p>Takes a while and makes the hub slow to answer while it runs. Changes nothing.
<form method=post action=start><button {'disabled' if state['busy'] else ''}>Start</button></form>
<p>{'Running. Reload to update.' if state['busy'] else ''}
<table><tr><th>Model<th>First word, reading everything<th>First word, cached<th>While voice works<th>Same, model pinned<th>Intents right<th>Memory{rows}</table>
{chat}<pre>{html.escape(chr(10).join(state['log'][-20:]))}</pre>"""


class Web(BaseHTTPRequestHandler):
    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        # Only Home Assistant's ingress proxy (and the app itself) may reach this page
        return self.client_address[0] in ("172.30.32.2", "127.0.0.1")

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, "text/plain", b"forbidden")
        if self.path.endswith("api/results"):
            return self.reply(200, "application/json", json.dumps(state["report"]).encode())
        self.reply(200, "text/html; charset=utf-8", page().encode())

    def do_POST(self):
        if not self.allowed() or not self.path.endswith("start"):
            return self.reply(403, "text/plain", b"forbidden")
        if not state["busy"]:
            state["busy"] = True
            threading.Thread(target=run_all, daemon=True).start()
        self.send_response(303)
        self.send_header("Location", "./")
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    saved = sorted(DATA.glob("results-*.json"), key=lambda p: p.stat().st_mtime)
    if saved:
        state["report"] = json.loads(saved[-1].read_text())
    ThreadingHTTPServer(("0.0.0.0", 8099), Web).serve_forever()
