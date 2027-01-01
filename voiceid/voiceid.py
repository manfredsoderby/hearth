"""Voice ID: a Wyoming speech-to-text proxy that tells who is speaking.

Sits between Home Assistant and the real speech-to-text app (Whisper/Parakeet).

Modes:
- listen: every request's audio goes to the real speech-to-text unchanged and
  as it arrives, so the words do not change. At the end of the audio, the
  speaker match runs at the same time as the speech-to-text. When the words
  come back, Voice ID waits at most ID_WAIT for the match, puts the result in
  Home Assistant as sensor.voice_id_speaker (so Allegra knows who asked), and
  then sends the words. The result is also written to ids-YYYY-MM-DD.jsonl
  (time, best match, all scores, seconds; no words, no audio). Nobody is
  blocked: unknown voices are handled as before.
- record: each request's audio is saved as a WAV for one person's voiceprint,
  and an empty transcript is returned (Allegra does nothing). After the set
  number of samples it switches to listen by itself. Samples already in the
  person's folder count, so a restart does not record again: delete the folder
  (or raise record_samples) to record more.

Voiceprints: at start, and after recording, every folder voices/<name>/ with
at least MIN_SAMPLES WAVs becomes a voiceprint (mean of normalised embeddings).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info
from wyoming.server import AsyncEventHandler, AsyncServer

log = logging.getLogger("voiceid")

MIN_SAMPLES = 5
SHARE_RETRY_S = 120  # after a failed write to the main folder, wait this long before trying it again
HUB_FOLDER = "voiceid-hub"  # voices and speaker log live on the hub (since 0.3.0)
PRINT_CACHE_VERSION = "ecapa-1"  # change when the voice model changes: old cached voiceprints are then ignored
IMPORT_WAIT_S = 30.0  # the one-time copy of voices from an old Mac folder may take this long at most
UPSTREAM_TIMEOUT = 60.0  # seconds to wait for the real speech-to-text's words
ID_WAIT = 0.5  # seconds the words may wait for the speaker match after they arrive
SENSOR = "sensor.voice_id_speaker"


def ha_publisher() -> Optional[Callable[[dict], None]]:
    """Writes the speaker to Home Assistant's state machine through the Supervisor proxy."""
    import urllib.request
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None

    def publish(record: dict) -> None:
        body = json.dumps({"state": record["speaker"], "attributes": {
            "friendly_name": "Voice ID speaker", "icon": "mdi:account-voice",
            "scores": record["scores"], "seconds": record["seconds"], "identified": record["time"],
            "background_db": record.get("background_db")}}).encode()
        req = urllib.request.Request(f"http://supervisor/core/api/states/{SENSOR}", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=2).read()
    return publish


# ---------- embeddings ----------

class SpeechBrainEmbedder:
    """ECAPA-TDNN (SpeechBrain, VoxCeleb). Loaded once; CPU."""

    def __init__(self, model_dir: str):
        import torch  # noqa: F401  (imported here so tests need no torch)
        from speechbrain.inference.speaker import EncoderClassifier

        self._torch = __import__("torch")
        self.model = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            savedir=model_dir,
            run_opts={"device": "cpu"},
        )

    def __call__(self, pcm: bytes, rate: int) -> np.ndarray:
        audio = pcm_to_float(pcm)
        if rate != 16000:
            audio = resample(audio, rate, 16000)
        with self._torch.no_grad():
            emb = self.model.encode_batch(self._torch.from_numpy(audio).unsqueeze(0))
        return normalise(emb.squeeze().cpu().numpy())


def pcm_to_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def background_db(pcm: bytes, rate: int) -> float:
    """How loud the quietest tenth of the clip is, in dB below full scale: the room without the speaker's words."""
    audio = pcm_to_float(pcm)
    size = max(1, rate // 20)  # 50 ms
    frames = audio[:len(audio) // size * size].reshape(-1, size)
    if not len(frames):
        return -96.0
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    return round(float(max(-96.0, 20 * np.log10(np.percentile(rms, 10) + 1e-9))), 1)


def resample(audio: np.ndarray, src: int, dst: int) -> np.ndarray:
    n = int(round(len(audio) * dst / src))
    return np.interp(np.linspace(0, len(audio), n, endpoint=False), np.arange(len(audio)), audio).astype(np.float32)


def normalise(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n else v


# ---------- voiceprints ----------

def read_wav(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path.name}: needs 16-bit audio")
        pcm = w.readframes(w.getnframes())
        if w.getnchannels() == 2:
            pcm = np.frombuffer(pcm, dtype=np.int16).reshape(-1, 2).mean(axis=1).astype(np.int16).tobytes()
        return pcm, w.getframerate()


def write_wav(path: Path, pcm: bytes, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def samples_fingerprint(wavs: list) -> str:
    """Names, sizes and times of a person's sample files: changes when a sample is added, removed or replaced."""
    h = hashlib.sha1(PRINT_CACHE_VERSION.encode())
    for w in wavs:
        st = w.stat()
        h.update(f"{w.name}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()


def build_voiceprints(voices_dir: Path, embed: Callable[[bytes, int], np.ndarray],
                      cache_file: Optional[Path] = None) -> dict[str, np.ndarray]:
    """One voiceprint per person with at least MIN_SAMPLES samples. A finished voiceprint is kept in cache_file
    and reused while that person's sample files are unchanged (start-up 31 s -> a few seconds)."""
    prints: dict[str, np.ndarray] = {}
    if not voices_dir.is_dir():
        return prints
    try:
        cache = json.loads(cache_file.read_text()) if cache_file and cache_file.exists() else {}
    except (OSError, ValueError):
        cache = {}
    new_cache: dict = {}
    for person in sorted(p for p in voices_dir.iterdir() if p.is_dir()):
        wavs = sorted(person.glob("*.wav"))
        if len(wavs) < MIN_SAMPLES:
            log.info("%s: %d samples, needs %d; no voiceprint yet", person.name, len(wavs), MIN_SAMPLES)
            continue
        fp = samples_fingerprint(wavs)
        hit = cache.get(person.name)
        if isinstance(hit, dict) and hit.get("fp") == fp and isinstance(hit.get("vec"), list):
            prints[person.name] = np.array(hit["vec"], dtype=np.float32)
            new_cache[person.name] = hit
            log.info("Voiceprint for %s from the saved copy (%d samples, unchanged)", person.name, len(wavs))
            continue
        embs = []
        for w in wavs:
            try:
                embs.append(embed(*read_wav(w)))
            except Exception as e:  # one bad file must not stop the rest
                log.warning("Skipped %s: %s", w.name, e)
        if embs:
            prints[person.name] = normalise(np.mean(embs, axis=0))
            new_cache[person.name] = {"fp": fp, "vec": [float(x) for x in prints[person.name]]}
            log.info("Voiceprint for %s from %d samples", person.name, len(embs))
    if cache_file and new_cache != cache:
        try:
            tmp = cache_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(new_cache))
            tmp.replace(cache_file)
        except OSError as e:
            log.warning("Could not save voiceprints to %s: %s", cache_file, e)
    return prints


def copy_voices(src: Path, dst: Path) -> int:
    """Copies voices/<name>/*.wav that are not in dst yet; writes dst/.imported when done. Returns the count."""
    n = 0
    for person in sorted(p for p in src.iterdir() if p.is_dir()):
        for wav in sorted(person.glob("*.wav")):
            target = dst / person.name / wav.name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(wav, target)
                n += 1
    dst.mkdir(parents=True, exist_ok=True)
    (dst / ".imported").write_text("done\n")
    return n


def import_voices(src: Path, dst: Path, wait: float = IMPORT_WAIT_S, copy: Callable[[Path, Path], int] = copy_voices) -> Optional[int]:
    """One-time copy from an old Mac folder. Runs in a thread, so a dead share cannot stall start-up.
    Returns the number of files copied, or None if it failed or took longer than `wait` seconds."""
    result: list = []

    def work() -> None:
        try:
            result.append(copy(src, dst))
        except OSError as e:
            log.warning("Voice import from %s failed: %s", src, e)

    t = threading.Thread(target=work, daemon=True, name="voice-import")
    t.start()
    t.join(wait)
    if t.is_alive():
        log.warning("Voice import from %s took longer than %.1f s (Mac asleep?); skipped, tried again at next start", src, wait)
        return None
    return result[0] if result else None


def resolve_folder(setting: str) -> tuple[str, Optional[str]]:
    """The folder under /share for voices and log, and an old Mac folder to import voices from (or None).
    A setting that points into the Mac share (macshare/...) is the old default: use the hub folder."""
    name = (setting or "").strip().strip("/")
    if not name:
        return HUB_FOLDER, None
    if name.split("/")[0] == "macshare":
        return HUB_FOLDER, name
    return name, None


MARGIN = 0.15  # the best match must beat the next one by this much


def identify(emb: np.ndarray, prints: dict[str, np.ndarray], threshold: float) -> tuple[str, dict[str, float]]:
    scores = {name: round(float(np.dot(emb, p)), 4) for name, p in prints.items()}
    if not scores:
        return "unknown", scores
    ranked = sorted(scores.values(), reverse=True)
    best = max(scores, key=scores.get)
    second = ranked[1] if len(ranked) > 1 else -1.0
    ok = scores[best] >= threshold and scores[best] - second >= MARGIN
    return (best if ok else "unknown"), scores


# ---------- shared state ----------

class State:
    def __init__(self, *, upstream: str, voices_dir: Path, log_dir: Path, threshold: float,
                 mode: str, record_speaker: str, record_samples: int,
                 embed: Optional[Callable[[bytes, int], np.ndarray]],
                 publish: Optional[Callable[[dict], None]] = None,
                 local_dir: Optional[Path] = None, cache_file: Optional[Path] = None):
        self.upstream = upstream
        self.voices_dir = voices_dir
        self.log_dir = log_dir
        self.threshold = threshold
        self.mode = mode
        self.record_speaker = record_speaker
        self.record_samples = record_samples
        self.embed = embed
        self.publish = publish
        # Hub-local copy of the speaker log. The main folder can be a network share on the
        # Mac; when the Mac sleeps, a write to it blocks for ~20 s. Writes therefore never
        # run in the request path (own thread pool) and fall back to this folder.
        self.local_dir = local_dir or log_dir
        self.writer = ThreadPoolExecutor(max_workers=2, thread_name_prefix="idlog")
        self.share_down_until = 0.0  # monotonic time: skip the main folder until then
        self.share_busy = False  # one write to the main folder is still running
        folder = voices_dir / record_speaker
        self.recorded = len(list(folder.glob("*.wav"))) if folder.is_dir() else 0
        if self.mode == "record" and self.recorded >= self.record_samples:
            log.info("%s already has %d samples; listen mode", record_speaker, self.recorded)
            self.mode = "listen"
        self.prints: dict[str, np.ndarray] = {}
        self.cache_file = cache_file
        self.lock = asyncio.Lock()  # one embedding at a time

    def next_sample_path(self) -> Path:
        folder = self.voices_dir / self.record_speaker
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob("*.wav"))) + 1
        while (folder / f"sample-{n:03d}.wav").exists():
            n += 1
        return folder / f"sample-{n:03d}.wav"

    def write_id(self, record: dict) -> None:
        """Blocking. Call only from the writer thread (see log_id)."""
        line = json.dumps(record) + "\n"
        name = f"ids-{dt.date.today().isoformat()}.jsonl"
        if time.monotonic() >= self.share_down_until and not self.share_busy:
            self.share_busy = True
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                with (self.log_dir / name).open("a") as f:
                    f.write(line)
                return
            except OSError as e:
                self.share_down_until = time.monotonic() + SHARE_RETRY_S
                log.warning("Speaker log folder not writable (%s); using %s for %d s",
                            e.strerror or type(e).__name__, self.local_dir, SHARE_RETRY_S)
            finally:
                self.share_busy = False
        if self.local_dir == self.log_dir:
            return  # nowhere else to write
        try:
            self.local_dir.mkdir(parents=True, exist_ok=True)
            with (self.local_dir / name).open("a") as f:
                f.write(line)
        except OSError as e:
            log.warning("Hub-local speaker log not writable (%s)", e.strerror or type(e).__name__)

    def log_id(self, record: dict) -> None:
        """Fire and forget: never makes a request wait for a disk or a network share."""
        self.writer.submit(self.write_id, record)


# ---------- Wyoming handler ----------

class Handler(AsyncEventHandler):
    def __init__(self, state: State, info: Info, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.state = state
        self.info = info
        self.transcribe: Optional[Transcribe] = None
        self.client: Optional[AsyncClient] = None
        self.buffer = bytearray()
        self.rate = 16000
        self.recording = False
        self.t_start = self.t_connect = 0.0

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self.info.event())
            return True
        if Transcribe.is_type(event.type):
            self.transcribe = Transcribe.from_event(event)
            return True
        if AudioStart.is_type(event.type):
            start = AudioStart.from_event(event)
            self.buffer = bytearray()
            self.rate = start.rate
            self.t_start = time.monotonic()
            self.t_connect = 0.0
            self.recording = self.state.mode == "record" and self.state.recorded < self.state.record_samples
            if not self.recording:
                await self._open_upstream(event)
                self.t_connect = time.monotonic() - self.t_start
            return True
        if AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            self.buffer.extend(chunk.audio)
            if self.client is not None:
                try:
                    await self.client.write_event(event)
                except Exception as e:
                    log.warning("Speech-to-text connection lost (%s)", type(e).__name__)
                    self.client = None
            return True
        if AudioStop.is_type(event.type):
            if self.recording:
                await self._finish_recording()
            else:
                await self._finish_listen(event)
            return False  # Home Assistant opens a new connection per request
        return True

    async def _open_upstream(self, audio_start: Event) -> None:
        try:
            self.client = AsyncClient.from_uri(self.state.upstream)
            await self.client.connect()
            await self.client.write_event((self.transcribe or Transcribe()).event())
            await self.client.write_event(audio_start)
        except Exception as e:
            log.warning("Speech-to-text unreachable (%s%s)", type(e).__name__, f": {e}" if str(e) else "")
            self.client = None

    async def _finish_listen(self, audio_stop: Event) -> None:
        text = ""
        id_task = None
        t_stop = time.monotonic()
        t_words = t_id = t_stop
        if self.state.embed and self.state.prints and self.buffer:
            id_task = asyncio.create_task(self._identify(bytes(self.buffer), self.rate))
        if self.client is None:
            await self.write_event(Transcript(text="").event())
            return
        try:
            await self.client.write_event(audio_stop)
            while True:
                ev = await asyncio.wait_for(self.client.read_event(), timeout=UPSTREAM_TIMEOUT)
                if ev is None:
                    break
                if Transcript.is_type(ev.type):
                    text = Transcript.from_event(ev).text
                    break
        except Exception as e:
            log.warning("Speech-to-text problem (%s%s)", type(e).__name__, f": {e}" if str(e) else "")
        finally:
            t_words = time.monotonic()
            await self.client.disconnect()
            self.client = None
        if id_task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(id_task), timeout=ID_WAIT)
            except asyncio.TimeoutError:
                log.info("Speaker match not ready in time; words sent without it")
                await self._publish({"speaker": "unknown", "scores": {}, "seconds": 0,
                                     "time": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
            except Exception:
                pass
        t_id = time.monotonic()
        await self.write_event(Transcript(text=text).event())  # words unchanged
        t_end = time.monotonic()
        log.info("Request: audio %.1f s, upstream connect %d ms, words %d ms, speaker wait %d ms, "
                 "reply %d ms, since start %.1f s",
                 len(self.buffer) / 2 / max(self.rate, 1), self.t_connect * 1000,
                 (t_words - t_stop) * 1000, (t_id - t_words) * 1000, (t_end - t_id) * 1000,
                 t_end - self.t_start)

    async def _publish(self, record: dict) -> None:
        if self.state.publish is None:
            return
        try:
            await asyncio.get_running_loop().run_in_executor(None, self.state.publish, record)
        except Exception as e:
            log.warning("Could not update %s (%s)", SENSOR, type(e).__name__)

    async def _identify(self, pcm: bytes, rate: int) -> None:
        async with self.state.lock:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            try:
                emb = await loop.run_in_executor(None, self.state.embed, pcm, rate)
            except Exception as e:
                log.warning("Identification failed (%s: %s)", type(e).__name__, e)
                return
            ms = round((loop.time() - t0) * 1000)
        who, scores = identify(emb, self.state.prints, self.state.threshold)
        seconds = round(len(pcm) / 2 / rate, 2)
        record = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                  "speaker": who, "scores": scores, "seconds": seconds, "ms": ms,
                  "background_db": background_db(pcm, rate)}
        await self._publish(record)
        self.state.log_id(record)
        log.info("Speaker: %s %s (%.1f s audio, %d ms, background %.0f dB)", who, scores, seconds, ms,
                 record["background_db"])

    async def _finish_recording(self) -> None:
        st = self.state
        path = st.next_sample_path()
        write_wav(path, bytes(self.buffer), self.rate)
        st.recorded += 1
        log.info("Recorded %s sample %d of %d (%s, %.1f s)", st.record_speaker, st.recorded,
                 st.record_samples, path.name, len(self.buffer) / 2 / self.rate)
        await self.write_event(Transcript(text="").event())
        if st.recorded >= st.record_samples:
            log.info("Recording done; back to listen mode")
            st.mode = "listen"
            if st.embed:
                asyncio.create_task(reload_voiceprints(st))


async def reload_voiceprints(state: State) -> None:
    async with state.lock:
        loop = asyncio.get_running_loop()
        state.prints = await loop.run_in_executor(None, build_voiceprints, state.voices_dir, state.embed, state.cache_file)


def make_info() -> Info:
    attribution = Attribution(name="Hearth", url="https://github.com/manfredsoderby/hearth")
    return Info(asr=[AsrProgram(
        name="voiceid", attribution=attribution, installed=True,
        description="Speaker ID proxy in front of the real speech-to-text", version="0.4.0",
        models=[AsrModel(name="voiceid", attribution=attribution, installed=True,
                         description="passes audio through", version="0.4.0", languages=["en"])])])


async def serve(state: State, uri: str) -> None:
    server = AsyncServer.from_uri(uri)
    info = make_info()
    log.info("Voice ID listening on %s, upstream %s, mode %s", uri, state.upstream, state.mode)
    await server.run(partial(Handler, state, info))


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(message)s")
    name, legacy = resolve_folder(os.environ.get("VOICEID_FOLDER", HUB_FOLDER))
    folder = Path("/share") / name
    folder.mkdir(parents=True, exist_ok=True)
    if legacy and not (folder / "voices" / ".imported").exists():
        log.info("Folder setting %s is on the Mac; voices and log now live on the hub in %s", legacy, folder)
        n = import_voices(Path("/share") / legacy / "voices", folder / "voices")
        log.info("Voice import: %s", f"{n} files copied" if n is not None else "not done")
    state = State(
        upstream=os.environ.get("UPSTREAM", "tcp://core-whisper:10300"),
        voices_dir=folder / "voices", log_dir=folder, local_dir=Path("/share/voiceid-hub"),
        threshold=float(os.environ.get("THRESHOLD", "0.30")),
        mode=os.environ.get("MODE", "listen"),
        record_speaker=os.environ.get("RECORD_SPEAKER", "manfred").strip().lower(),
        record_samples=int(os.environ.get("RECORD_SAMPLES", "30")),
        embed=SpeechBrainEmbedder("/data/models"),
        publish=ha_publisher(),
        cache_file=Path(os.environ.get("VOICEPRINT_CACHE", "/data/voiceprints.json")),
    )
    state.prints = build_voiceprints(state.voices_dir, state.embed, state.cache_file)
    asyncio.run(serve(state, "tcp://0.0.0.0:10350"))


if __name__ == "__main__":
    main()
