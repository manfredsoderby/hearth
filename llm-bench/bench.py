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
Rooms: living room, kitchen, bedroom, corridor. Every room has lights. No other rooms or devices exist.
Allowed command forms (copy them exactly, numbers as digits):
turn on the lights in the <room>
turn off the lights in the <room>
set <room> brightness to <N> percent      (N from 1 to 100)
set the <room> color temperature to <K> kelvin      (K from 2700 to 6500)
set a timer for <N> minutes
what time is it
Rules:
- One command per line, nothing else.
- Repeat the room in every command that needs it.
- Warm, warmest, warm white, lowest temperature = 2700 kelvin. Cold, coldest, cool white, highest temperature = 6500 kelvin.
- Dim = 30 percent. Bright, full, full brightness = 100 percent. Half = 50 percent.
- Ignore filler words. If the person corrects themselves, use only what they finally meant.
- If ANY part of the request is not one of these commands (a question, chat, a check, other devices, unrelated speech), answer only: NONE"""

EXAMPLES = [
    ("um switch the kitchen no the bedroom lights on and make them warm",
     "turn on the lights in the bedroom\nset the bedroom color temperature to 2700 kelvin"),
    ("turn off the corridor light and tell me the news", "NONE"),
    ("timer for fifteen minutes and living room at forty percent",
     "set a timer for 15 minutes\nset living room brightness to 40 percent"),
]

TESTS = [(t["text"], t["expected"]) for t in json.load(open("/tests.json"))]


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
    return sorted(l.strip().lower().rstrip(".").replace("set the ", "set ").replace("the the", "the")
                  for l in lines if l.strip())


def equivalent(answer_lines, expected):
    """Same commands, allowing a dropped 'turn on' where a brightness or colour command for that room
    turns the light on anyway."""
    a, e = norm(answer_lines), norm(expected)
    if a == e:
        return True
    e2 = [x for x in e if not (x.startswith("turn on the lights in the ")
                               and any(y.startswith(("set " + x[26:] + " ")) for y in e))]
    return a == e2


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
                                   "messages": [{"role": "system", "content": SYSTEM}]
                                   + [m for q, ans in EXAMPLES for m in ({"role": "user", "content": q}, {"role": "assistant", "content": ans})]
                                   + [{"role": "user", "content": text}],
                                   "options": {"temperature": 0, "num_thread": threads, "num_predict": 80}})
            wall = time.time() - t
            answer = r["message"]["content"].strip()
            row = {"model": model, "warmup": i == 0, "text": text[:120], "answer": answer,
                   "correct": norm(answer.splitlines()) == norm(expected),
                   "equivalent": equivalent(answer.splitlines(), expected), "expected": expected, "wall_s": round(wall, 2),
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
             "equivalent": f'{sum(r["equivalent"] for r in rows)}/{len(rows)}',
             "median_s": round(statistics.median(walls), 2), "max_s": max(walls),
             "out_tok_per_s": round(sum(r["out_tokens"] or 0 for r in rows) / max(0.01, sum(r["out_s"] for r in rows)), 1)}
        summary.append(s)
        print("SUMMARY " + json.dumps(s), flush=True)
        call("/api/generate", {"model": model, "keep_alive": 0})   # free the memory before the next model
    print("DONE " + json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
