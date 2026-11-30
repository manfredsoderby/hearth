"""Temporary benchmark: a small local model rewrites loose wording into Home Assistant's own command forms.
Logs, per model and sentence: the answer, time to answer, tokens read and written. Results also go to
/share/llm-bench/results.jsonl. Only test sentences are used; nothing is sent to Home Assistant."""
import json
import os
import statistics
import time
import urllib.request

API = "http://127.0.0.1:11434"

SYSTEM = """You turn a spoken home request into Home Assistant commands.
Rooms: living room, kitchen, bedroom, corridor. Every room has lights.
Allowed command forms (copy them exactly, numbers as digits):
turn on the lights in the <room>
turn off the lights in the <room>
set <room> brightness to <N> percent
set the <room> color temperature to <K> kelvin
set a timer for <N> minutes
what time is it
Rules:
- One command per line, nothing else.
- Repeat the room in every command that needs it.
- warmest or warm white = 2700 kelvin; coolest or cold white = 6500 kelvin; dim = 30 percent.
- Ignore filler words and self-corrections; use what the person finally meant.
- If ANY part of the request is not one of these commands (a question, chat, unrelated speech), answer only: NONE"""

TESTS = [
    ("Can you set uh turn on the lights in the bedroom, but please do it at the lowest possible temperature at fifteen percent brightness. Thank you.",
     ["turn on the lights in the bedroom", "set bedroom brightness to 15 percent", "set the bedroom color temperature to 2700 kelvin"]),
    ("turn on the bedroom lights and the kitchen light", ["turn on the lights in the bedroom", "turn on the lights in the kitchen"]),
    ("set the bedroom lights to 15 percent", ["set bedroom brightness to 15 percent"]),
    ("dim the bedroom lights", ["set bedroom brightness to 30 percent"]),
    ("set the living room lights to warm white", ["set the living room color temperature to 2700 kelvin"]),
    ("turn on the lights in the bedroom at fifteen percent brightness", ["turn on the lights in the bedroom", "set bedroom brightness to 15 percent"]),
    ("can you turn on the lights in the bedroom please thank you", ["turn on the lights in the bedroom"]),
    ("set a timer for ten minutes and turn off the kitchen light", ["set a timer for 10 minutes", "turn off the lights in the kitchen"]),
    ("lights off in the corridor please", ["turn off the lights in the corridor"]),
    ("make the kitchen really bright", ["set kitchen brightness to 100 percent"]),
    ("what's the capital of France", ["NONE"]),
    ("turn on the kitchen light and tell me a joke", ["NONE"]),
    ("Can you turn on the lights in the bedroom, please? My wife and I couldn't help noticing that there were a large number of buildings that appeared to be empty and unusual, so specifically at the old castle.",
     ["NONE"]),
    ("I think you got that one.", ["NONE"]),
]


def call(path, body, timeout=1800):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def wait_for_server():
    for _ in range(120):
        try:
            urllib.request.urlopen(API + "/api/version", timeout=2)
            return
        except Exception:
            time.sleep(1)
    raise SystemExit("Ollama did not start")


def norm(lines):
    return sorted(l.strip().lower().rstrip(".") for l in lines if l.strip())


def main():
    opts = json.load(open("/data/options.json"))
    models = [m.strip() for m in opts["models"].split(",") if m.strip()]
    threads = int(opts.get("threads", 6))
    out_dir = "/share/llm-bench"
    os.makedirs(out_dir, exist_ok=True)
    out = open(os.path.join(out_dir, "results.jsonl"), "a")
    wait_for_server()
    print("Ollama ready; models:", models, flush=True)
    summary = []
    for model in models:
        t = time.time()
        call("/api/pull", {"model": model, "stream": False})
        print(f"[{model}] downloaded in {time.time() - t:.0f} s", flush=True)
        rows = []
        for i, (text, expected) in enumerate([TESTS[0]] + TESTS):   # first run = load + warm-up, not scored
            t = time.time()
            r = call("/api/chat", {"model": model, "stream": False, "keep_alive": "30m",
                                   "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                                   "options": {"temperature": 0, "num_thread": threads, "num_predict": 80}})
            wall = time.time() - t
            answer = r["message"]["content"].strip()
            row = {"model": model, "warmup": i == 0, "text": text[:80], "answer": answer,
                   "correct": norm(answer.splitlines()) == norm(expected), "wall_s": round(wall, 2),
                   "prompt_tokens": r.get("prompt_eval_count"), "prompt_s": round((r.get("prompt_eval_duration") or 0) / 1e9, 2),
                   "out_tokens": r.get("eval_count"), "out_s": round((r.get("eval_duration") or 0) / 1e9, 2),
                   "load_s": round((r.get("load_duration") or 0) / 1e9, 2)}
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(json.dumps(row), flush=True)
            if i:
                rows.append(row)
        walls = [r["wall_s"] for r in rows]
        s = {"model": model, "correct": f'{sum(r["correct"] for r in rows)}/{len(rows)}',
             "median_s": round(statistics.median(walls), 2), "max_s": max(walls),
             "out_tok_per_s": round(sum(r["out_tokens"] or 0 for r in rows) / max(0.01, sum(r["out_s"] for r in rows)), 1)}
        summary.append(s)
        print("SUMMARY " + json.dumps(s), flush=True)
        call("/api/generate", {"model": model, "keep_alive": 0})   # free the memory before the next model
    print("DONE " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
