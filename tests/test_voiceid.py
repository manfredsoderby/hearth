"""Voice ID tests: words pass through unchanged and are not delayed by identification; record mode
saves WAVs, returns no words and switches back to listen; voiceprints and the threshold work.
The fake speech-to-text is slow on purpose (like the real one). Run: python tests/test_voiceid.py"""
import asyncio
import json
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "voiceid"))
import voiceid as v  # noqa: E402
from wyoming.asr import Transcribe, Transcript  # noqa: E402
from wyoming.audio import AudioChunk, AudioStart, AudioStop  # noqa: E402
from wyoming.client import AsyncClient  # noqa: E402
from wyoming.server import AsyncEventHandler, AsyncServer  # noqa: E402

fails = 0
STT_DELAY = 0.8  # seconds, like Parakeet on a long request
EMBED_DELAY = 1.0  # seconds, slower than the real model on purpose


def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL"), name)
    fails += not ok


class FakeSTT(AsyncEventHandler):
    """Collects audio; after AudioStop waits STT_DELAY and answers with the byte count."""
    received = []

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.n = 0

    async def handle_event(self, event):
        if AudioChunk.is_type(event.type):
            self.n += len(AudioChunk.from_event(event).audio)
        if AudioStop.is_type(event.type):
            FakeSTT.received.append(self.n)
            await asyncio.sleep(STT_DELAY)
            await self.write_event(Transcript(text=f"heard {self.n} bytes").event())
            return False
        return True


def voice(level: int, seconds: float = 2.0) -> bytes:
    """A fake 'voice': constant level, so the fake embedder can tell people apart."""
    return np.full(int(16000 * seconds), level, dtype=np.int16).tobytes()


def fake_embed(pcm: bytes, rate: int) -> np.ndarray:
    time.sleep(EMBED_DELAY)
    level = float(np.frombuffer(pcm, dtype=np.int16).mean())
    return v.normalise(np.array([np.cos(level / 1000), np.sin(level / 1000)]))


async def request(uri: str, pcm: bytes) -> tuple[str, float]:
    t0 = time.monotonic()
    async with AsyncClient.from_uri(uri) as c:
        await c.write_event(Transcribe(language="en").event())
        await c.write_event(AudioStart(rate=16000, width=2, channels=1).event())
        for i in range(0, len(pcm), 2048):
            await c.write_event(AudioChunk(rate=16000, width=2, channels=1, audio=pcm[i:i + 2048]).event())
        await c.write_event(AudioStop().event())
        while True:
            ev = await c.read_event()
            if Transcript.is_type(ev.type):
                return Transcript.from_event(ev).text, time.monotonic() - t0


published = []


class HungDir:
    """Stands for the Mac share while the Mac sleeps: every call hangs, then fails with 'Host is down'."""
    def __init__(self, hang):
        self.hang = hang
        self.calls = 0

    def mkdir(self, **kw):
        self.calls += 1
        time.sleep(self.hang)
        raise OSError(112, "Host is down")

    def __eq__(self, other):
        return self is other

    __hash__ = object.__hash__


def set_delay(x):
    global EMBED_DELAY
    EMBED_DELAY = x


async def main():
    tmp = Path(tempfile.mkdtemp())
    stt = AsyncServer.from_uri("tcp://127.0.0.1:10391")
    stt_task = asyncio.create_task(stt.run(FakeSTT))
    await asyncio.sleep(0.2)

    state = v.State(upstream="tcp://127.0.0.1:10391", voices_dir=tmp / "voices", log_dir=tmp,
                    threshold=0.9, mode="record", record_speaker="manfred", record_samples=6,
                    embed=fake_embed, publish=published.append)
    proxy = AsyncServer.from_uri("tcp://127.0.0.1:10392")
    proxy_task = asyncio.create_task(proxy.run(partial(v.Handler, state, v.make_info())))
    await asyncio.sleep(0.2)
    uri = "tcp://127.0.0.1:10392"

    # Record mode: 6 samples, no words, nothing sent to speech-to-text.
    texts = [(await request(uri, voice(1000)))[0] for _ in range(6)]
    wavs = sorted((tmp / "voices" / "manfred").glob("*.wav"))
    check("record: 6 WAVs saved", len(wavs) == 6)
    check("record: no words returned", texts == [""] * 6)
    check("record: nothing sent to speech-to-text", FakeSTT.received == [])
    pcm, rate = v.read_wav(wavs[0])
    check("record: WAV holds the audio unchanged", pcm == voice(1000) and rate == 16000)
    check("record: switches back to listen after the set number", state.mode == "listen")

    await asyncio.sleep(6 * EMBED_DELAY + 1)  # voiceprint build after recording
    check("voiceprint built from the samples", list(state.prints) == ["manfred"])

    # Listen mode: words unchanged, all audio forwarded, timing not delayed by identification.
    pcm = voice(1000)
    text, secs = await request(uri, pcm)
    check("listen: words from speech-to-text pass through", text == f"heard {len(pcm)} bytes")
    check("listen: all audio forwarded", FakeSTT.received[-1] == len(pcm))
    check(f"listen: slow match delays the words at most ID_WAIT ({secs:.2f} s < {STT_DELAY + v.ID_WAIT + 0.3:.1f} s)",
          secs < STT_DELAY + v.ID_WAIT + 0.3)
    check("listen: match runs beside speech-to-text, so it is ready with the words", published and published[0]["speaker"] == "manfred")

    await asyncio.sleep(EMBED_DELAY + 0.5)
    log_lines = [json.loads(l) for f in tmp.glob("ids-*.jsonl") for l in f.read_text().splitlines()]
    check("listen: known voice logged as manfred", log_lines and log_lines[-1]["speaker"] == "manfred")
    check("listen: late match still updates the sensor", published[-1]["speaker"] == "manfred")

    # Fast match (like the real model on a short request): the sensor is set before the words arrive.
    set_delay(0.1)
    order = []
    state.publish = lambda r: order.append(("sensor", r["speaker"]))
    text, _ = await request(uri, voice(1000))
    order.append(("words", text))
    check("listen: fast match -> sensor set before the words", [o[0] for o in order] == ["sensor", "words"] and order[0][1] == "manfred")
    # Very slow match: words wait ID_WAIT, then go with the sensor set to unknown; the real result follows.
    set_delay(2.5)
    order.clear()
    text, secs = await request(uri, voice(1000))
    order.append(("words", text))
    check(f"listen: very slow match -> words after at most ID_WAIT ({secs:.2f} s)", secs < STT_DELAY + v.ID_WAIT + 0.3)
    check("listen: very slow match -> sensor unknown before the words", order[:2] == [("sensor", "unknown"), ("words", text)])
    await asyncio.sleep(2.5)
    check("listen: very slow match -> real result follows", order[-1] == ("sensor", "manfred"))
    set_delay(1.0)

    # Restart in record mode with enough samples already saved: listen, nothing recorded.
    st2 = v.State(upstream="x", voices_dir=tmp / "voices", log_dir=tmp, threshold=0.9, mode="record",
                  record_speaker="manfred", record_samples=6, embed=None)
    check("restart: samples already there -> listen mode", st2.mode == "listen")
    st3 = v.State(upstream="x", voices_dir=tmp / "voices", log_dir=tmp, threshold=0.9, mode="record",
                  record_speaker="manfred", record_samples=8, embed=None)
    check("restart: records only the missing samples", st3.mode == "record" and st3.recorded == 6)
    check("listen: log has no words or audio", log_lines and set(log_lines[-1]) == {"time", "speaker", "scores", "seconds", "ms", "background_db"})

    await request(uri, voice(2500))  # a different 'voice'
    await asyncio.sleep(EMBED_DELAY + 0.5)
    log_lines = [json.loads(l) for f in tmp.glob("ids-*.jsonl") for l in f.read_text().splitlines()]
    check("listen: other voice logged as unknown, and still answered", log_lines[-1]["speaker"] == "unknown")

    # The speaker-log folder hangs (Mac asleep): words must NOT wait for it (incident 7-8 Dec: 21 s).
    set_delay(0.1)
    hung = HungDir(2.5)
    local = tmp / "hub-local"
    state.log_dir, state.local_dir = hung, local
    text, secs = await request(uri, voice(1000))
    check(f"hung log folder: words not delayed ({secs:.2f} s < {STT_DELAY + v.ID_WAIT + 0.3:.1f} s)", secs < STT_DELAY + v.ID_WAIT + 0.3)
    check("hung log folder: words unchanged", text == f"heard {len(voice(1000))} bytes")
    await asyncio.sleep(3.0)
    rows = [json.loads(l) for f in local.glob("ids-*.jsonl") for l in f.read_text().splitlines()]
    check("hung log folder: record lands in the hub-local folder after the failure", len(rows) == 1 and rows[0]["speaker"] == "manfred")
    text, secs = await request(uri, voice(1000))
    await asyncio.sleep(0.4)
    rows = [json.loads(l) for f in local.glob("ids-*.jsonl") for l in f.read_text().splitlines()]
    check("hung log folder: next request skips the dead folder (goes straight to hub-local)", len(rows) == 2 and hung.calls == 1)
    check(f"hung log folder: next request is fast too ({secs:.2f} s)", secs < STT_DELAY + v.ID_WAIT + 0.3)
    state.log_dir = state.local_dir = tmp

    # Speech-to-text down: empty words, no crash, next request still works after it returns.
    stt_task.cancel()
    await asyncio.sleep(0.2)
    try:
        text, _ = await asyncio.wait_for(request(uri, voice(1000)), timeout=10)
        check("speech-to-text down: empty words, no hang", text == "")
    except Exception as e:
        check(f"speech-to-text down: empty words, no hang ({type(e).__name__})", False)

    # identify() unit checks
    who, scores = v.identify(np.array([1.0, 0.0]), {"a": np.array([1.0, 0.0]), "b": np.array([0.0, 1.0])}, 0.3)
    check("identify: best above threshold wins", who == "a" and scores == {"a": 1.0, "b": 0.0})
    who, _ = v.identify(v.normalise(np.array([1.0, 0.9])), {"a": np.array([1.0, 0.0]), "b": np.array([0.0, 1.0])}, 0.3)
    check("identify: two close matches -> unknown (margin)", who == "unknown")
    who, _ = v.identify(np.array([1.0, 0.0]), {}, 0.3)
    check("identify: no voiceprints -> unknown", who == "unknown")

    # Hub only (0.3.0): voices are copied once from an old Mac folder; a dead Mac cannot stall the copy.
    import tempfile as _tf
    base = Path(_tf.mkdtemp())
    old = base / "mac" / "voices"
    for who_, lvl in (("manfred", 1000), ("alice", -1000)):
        for i in range(6):
            v.write_wav(old / who_ / f"sample-{i:03d}.wav", voice(lvl, 0.5), 16000)
    hub = base / "hub" / "voices"
    t0 = time.monotonic()
    n = v.import_voices(old, hub)
    check("import: 12 sample files copied", n == 12 and len(list(hub.rglob("*.wav"))) == 12)
    check("import: marker written", (hub / ".imported").exists())
    check("import: second run copies nothing", v.import_voices(old, hub) == 0)
    prints = v.build_voiceprints(hub, lambda pcm, rate: v.normalise(np.array([np.cos(float(np.frombuffer(pcm, dtype=np.int16).mean()) / 1000), np.sin(float(np.frombuffer(pcm, dtype=np.int16).mean()) / 1000)])))
    check("import: voiceprints built from the hub copy", sorted(prints) == ["alice", "manfred"])

    def hang(src, dst):
        time.sleep(5)
        return 1
    t0 = time.monotonic()
    got = v.import_voices(old, base / "hub2" / "voices", wait=0.3, copy=hang)
    check(f"import: dead Mac gives up in time ({time.monotonic() - t0:.2f} s)", got is None and time.monotonic() - t0 < 1.0)

    def broken(src, dst):
        raise OSError(112, "Host is down")
    check("import: error is caught, start-up goes on", v.import_voices(old, base / "hub3" / "voices", wait=1, copy=broken) is None)
    check("folder: old Mac setting -> hub folder + import source", v.resolve_folder("macshare/voiceid") == ("voiceid-hub", "macshare/voiceid"))
    check("folder: empty -> hub folder, no import", v.resolve_folder("") == ("voiceid-hub", None))
    check("folder: hub setting kept", v.resolve_folder("voiceid-hub") == ("voiceid-hub", None))
    check("folder: other hub folder kept", v.resolve_folder("/mine/") == ("mine", None))

    # Voiceprint cache (0.3.1): a finished voiceprint is reused while the person's samples are unchanged.
    calls = []

    def counting_embed(pcm, rate):
        calls.append(1)
        lvl = float(np.frombuffer(pcm, dtype=np.int16).mean())
        return v.normalise(np.array([np.cos(lvl / 1000), np.sin(lvl / 1000)]))
    cache = base / "prints.json"
    p1 = v.build_voiceprints(hub, counting_embed, cache)
    first = len(calls)
    p2 = v.build_voiceprints(hub, counting_embed, cache)
    check("cache: first build embeds all 12 samples", first == 12 and sorted(p1) == ["alice", "manfred"])
    check("cache: second build embeds nothing and gives the same voiceprints", len(calls) == first and all(np.allclose(p1[k], p2[k], atol=1e-5) for k in p1))
    v.write_wav(hub / "alice" / "sample-006.wav", voice(-1000, 0.5), 16000)
    before = len(calls)
    v.build_voiceprints(hub, counting_embed, cache)
    check("cache: a new sample redoes only that person (7 files)", len(calls) - before == 7)
    cache.write_text("not json")
    before = len(calls)
    p3 = v.build_voiceprints(hub, counting_embed, cache)
    check("cache: a damaged cache file is rebuilt, no crash", len(calls) - before == 13 and sorted(p3) == ["alice", "manfred"])

    quiet = (np.concatenate([np.zeros(8000), 0.5 * np.ones(8000)]) * 32767).astype(np.int16).tobytes()
    noisy = (0.05 * np.ones(16000) * 32767).astype(np.int16).tobytes()
    check("background: silence between words reads very low", v.background_db(quiet, 16000) <= -90)
    check("background: constant noise reads as its level", abs(v.background_db(noisy, 16000) + 26) < 1)
    check("background: an empty clip does not crash", v.background_db(b"", 16000) == -96.0)

    proxy_task.cancel()


asyncio.run(main())
print(f"\n{'all passed' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
