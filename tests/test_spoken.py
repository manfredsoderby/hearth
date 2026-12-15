"""SpokenReader + MiniWebSocket against a fake Home Assistant websocket (real RFC 6455 framing over a local socket)."""
import base64, hashlib, json, os, socket, sys, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "screensaver"))
import screensaver as ss

RUNS = {}          # run id -> events
PING_FIRST = [True]

def frame(obj, op=0x1):
    d = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    n = len(d)
    h = bytes([0x80 | op]) + (bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big"))
    return h + d

def read_frame(c):
    def rd(n):
        b = b""
        while len(b) < n:
            x = c.recv(n - len(b))
            if not x: raise EOFError
            b += x
        return b
    while True:
        b1, b2 = rd(2); n = b2 & 0x7F
        if n == 126: n = int.from_bytes(rd(2), "big")
        m = rd(4); d = bytes(x ^ m[i % 4] for i, x in enumerate(rd(n)))
        if b1 & 0x0F == 0xA: continue          # the client's pong
        return json.loads(d)

def serve(lsock):
    while True:
        try: c, _ = lsock.accept()
        except OSError: return
        head = b""
        while b"\r\n\r\n" not in head: head += c.recv(1)
        key = [l.split(b": ")[1] for l in head.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        c.sendall(frame({"type": "auth_required"}))
        try:
            assert read_frame(c)["access_token"] == "tok"
            c.sendall(frame({"type": "auth_ok"}))
            while True:
                m = read_frame(c); t = m["type"]
                c.sendall(frame(b"", 0x9))   # a ping in the middle must not confuse the client
                if t == "assist_pipeline/pipeline/list":
                    r = {"preferred_pipeline": "p1", "pipelines": [{"id": "p1"}]}
                elif t == "assist_pipeline/pipeline_debug/list":
                    r = {"pipeline_runs": [{"pipeline_run_id": k} for k in RUNS]}
                else:
                    r = {"events": RUNS[m["pipeline_run_id"]]}
                c.sendall(frame({"id": m["id"], "type": "result", "success": True, "result": r}))
        except (EOFError, OSError, AssertionError):
            c.close()

def run(heard, speech):
    ev = [{"type": "run-start"}, {"type": "intent-start", "data": {"intent_input": heard}}]
    if speech is not None:
        ev.append({"type": "intent-end", "data": {"intent_output": {"response": {"speech": {"plain": {"speech": speech}}}}}})
    return ev

ls = socket.socket(); ls.bind(("127.0.0.1", 0)); ls.listen(2)
threading.Thread(target=serve, args=(ls,), daemon=True).start()

class Bus:
    def __init__(self): self.got = []
    def emit(self, k, *a, **kw): self.got.append(k)

RUNS["old"] = run("earlier", "Old answer.")
bus = Bus()
rd = ss.SpokenReader("tok", bus=bus, ws=ss.MiniWebSocket("127.0.0.1", ls.getsockname()[1], "/"))
assert rd.poll() is None and rd.ok, "first poll only marks what exists (no replay after a restart)"
assert rd.poll() is None
RUNS["a"] = run("turn on the kitchen light", "Done.")                       # local reply
assert rd.poll() == "Done."
assert rd.poll() is None, "a run is read once"
RUNS["b"] = run("why is the sky blue", "The sky looks blue because air scatters short wavelengths of sunlight more than long ones.")   # Claude reply
assert rd.poll().startswith("The sky looks blue")
RUNS["c"] = run("thank you so much", "You're welcome.")
assert rd.poll() == "You're welcome." and "delight" in bus.got
RUNS["d"] = run("mumble", "Sorry, I didn't catch that.")
assert rd.poll().startswith("Sorry") and "confuse" in bus.got and "sorry" not in bus.got
RUNS["e"] = run("open the pod bay doors", "I can't do that.")
rd.poll(); assert "sorry" in bus.got
RUNS["f"] = run("still thinking", None)                                     # no answer yet
assert rd.poll() is None
RUNS["f"] = run("still thinking", "Ok.")
assert rd.poll() == "Ok.", "a run without an answer is read once the answer exists"
RUNS["g1"] = run("x", "Older."); RUNS["g2"] = run("y", "Newest.")
assert rd.poll() == "Newest." and rd.poll() is None, "several at once: newest only, none replayed"
# connection lost -> ok False, then recovers
rd.ws.sock.close()
assert rd.poll() is None and not rd.ok
RUNS["h"] = run("z", "Back again.")
got = [rd.poll(), rd.poll()]
assert "Back again." in got, "a reply that came while the link was down is still delivered after reconnect"
assert rd.ok
ls.close()
rd2 = ss.SpokenReader("tok", ws=ss.MiniWebSocket("127.0.0.1", 1, "/", timeout=1))
assert rd2.poll() is None and not rd2.ok
print("spoken reader: all tests passed")
