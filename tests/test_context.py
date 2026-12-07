"""Context tests: the estimate of what was spoken, interrupt detection from state changes, clearing.
The 10 (characters, seconds) pairs are real answers measured on the hub on 7 Dec 2026. Run: python tests/test_context.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "context"))
import context as cx  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


REAL = [(185, 10.76), (213, 11.86), (94, 5.04), (55, 2.96), (50, 3.72), (86, 5.86), (19, 2.12), (23, 1.98), (280, 17.43), (56, 2.89)]
WORDS = "the sun was low and the kitchen smelled of coffee while a long quiet answer kept going on and on".split()


def text_of(n):
    out = ""
    i = 0
    while len(out) < n:
        out += (" " if out else "") + WORDS[i % len(WORDS)]
        i += 1
    return out[:n].rstrip()


class FakePub:
    def __init__(self):
        self.calls = []

    async def set(self, state, attributes):
        self.calls.append((state, attributes))


class FakeHub:
    async def command(self, *a, **k):
        return None


def make(start=1000.0):
    pub = FakePub()
    return cx.Context(FakeHub(), pub, "assist_satellite.x", now=start), pub


async def feed_reply(c, text, at):
    await c.add("c1", {"role": "assistant", "content": text, "created": at, "agent_id": "x"})


async def turn(c, t0, text, spoken_seconds, then_listening_after):
    """processing at t0, responding at t0+1, idle after spoken_seconds, listening after a gap; returns the time of listening."""
    await feed_reply(c, text, t0 + 0.5)
    await c.on_state("processing", t0)
    await c.on_state("responding", t0 + 1)
    await c.on_state("idle", t0 + 1 + spoken_seconds)
    if then_listening_after is not None:
        await c.on_state("listening", t0 + 1 + spoken_seconds + then_listening_after)


async def main():
    # --- the estimate -------------------------------------------------------
    t = text_of(280)
    s = cx.spoken_part(t, 8.0)
    check("half-way estimate is a prefix of the reply", s is not None and t.startswith(s))
    check("estimate ends on a whole word", s is not None and (len(s) == len(t) or t[len(s)] == " "))
    check("estimate is below the plain 17-chars/s figure (safety margin)", len(s) < (8.0 - 0.33) / 0.0578)
    check("answer that ran to its end is not an interrupt", cx.spoken_part(t, 17.4) is None)
    check("interrupt in the first second claims nothing", cx.spoken_part(t, 1.2) == "")
    check("empty text gives None", cx.spoken_part("", 5) is None)
    # real answers that finished by themselves must never be called interrupted
    for chars, secs in REAL:
        check(f"real finished answer, {chars} chars in {secs} s: not flagged", cx.spoken_part(text_of(chars), secs) is None)
    # real answers cut at half their real length must claim less than half the text
    for chars, secs in REAL:
        if chars < 60:
            continue
        got = cx.spoken_part(text_of(chars), secs / 2)
        check(f"real answer {chars} chars cut at half: claims at most half", got is not None and len(got) <= chars / 2 + 1)

    # --- interrupt detection ----------------------------------------------------
    c, pub = make()
    text = text_of(200)
    await turn(c, 1100, text, 5.0, 0.1)
    check("interrupt published", pub.calls and pub.calls[-1][0] == "interrupted")
    got = pub.calls[-1][1] if pub.calls else {}
    check("spoken text is a prefix of the reply", text.startswith(got.get("spoken", "x")) and len(got.get("spoken", "")) > 0)
    check("full reply kept", got.get("full") == text)
    await c.on_state("processing", 1110)
    await c.on_state("responding", 1111)
    check("cleared when the next answer starts", pub.calls[-1][0] == "none")

    c, pub = make()
    await turn(c, 1100, text, 5.0, 3.0)
    check("listening 3 s after the end is not an interrupt", not pub.calls)

    c, pub = make()
    await turn(c, 1100, text, text_of(200) and cx.expected_seconds(text), 0.1)
    check("answer that ended by itself, then listening at once: not an interrupt", not pub.calls)

    c, pub = make()
    await feed_reply(c, text, 1099)
    await c.on_state("idle", 1100)
    await c.on_state("responding", 1101)      # an announcement (alarm): idle -> responding, no processing
    await c.on_state("idle", 1104)
    await c.on_state("listening", 1104.1)
    check("announcement interrupted by the wake word: no stale text published", not pub.calls)

    c, pub = make()
    await turn(c, 1100, text, 5.0, 0.1)
    await c.tick(now=1100 + 6 + 100)
    check("still there before the clear time", pub.calls[-1][0] == "interrupted")
    await c.tick(now=1100 + 6 + 200)
    check("cleared after 180 s", pub.calls[-1][0] == "none")

    c, pub = make(start=5000.0)
    await feed_reply(c, "old answer", 100.0)
    check("history from before the start is ignored", c.last_reply is None)

    c, pub = make()
    await c.add("c1", {"role": "assistant", "content": "", "created": 1100, "tool_calls": [{"tool_name": "x"}]})
    check("assistant tool calls are not answers", c.last_reply is None)
    await c.add("c1", {"role": "assistant", "content": "Done.", "created": 1101})
    await c.add("c1", {"role": "assistant", "content": "Done.", "created": 1101})
    check("replayed content is counted once", len(c.seen) == 1)


asyncio.run(main())
print(f"\n{'all context tests pass' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
