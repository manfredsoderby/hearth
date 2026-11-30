"""Voice ID: a Wyoming speech-to-text proxy that tells who is speaking.

Sits between Home Assistant and the real speech-to-text app (Whisper/Parakeet).

Modes:
- listen: every request's audio goes to the real speech-to-text unchanged and
  as it arrives, so the words and their timing do not change. After the reply
  is sent, the audio is compared with the voiceprints and the result is written
  to ids-YYYY-MM-DD.jsonl (time, best match, all scores, seconds; no words, no
  audio). Nothing is blocked: unknown voices are handled as before.
- record: each request's audio is saved as a WAV for one person's voiceprint,
  and an empty transcript is returned (Allegra does nothing). After the set
  number of samples it switches to listen by itself.

Voiceprints: at start, and after recording, every folder voices/<name>/ with
at least MIN_SAMPLES WAVs becomes a voiceprint (mean of normalised embeddings).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import wave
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
UPSTREAM_TIMEOUT = 60.0  # seconds to wait for the real speech-to-text's words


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


def build_voiceprints(voices_dir: Path, embed: Callable[[bytes, int], np.ndarray]) -> dict[str, np.ndarray]:
    prints: dict[str, np.ndarray] = {}
    if not voices_dir.is_dir():
        return prints
    for person in sorted(p for p in voices_dir.iterdir() if p.is_dir()):
        wavs = sorted(person.glob("*.wav"))
        if len(wavs) < MIN_SAMPLES:
            log.info("%s: %d samples, needs %d; no voiceprint yet", person.name, len(wavs), MIN_SAMPLES)
            continue
        embs = []
        for w in wavs:
            try:
                embs.append(embed(*read_wav(w)))
            except Exception as e:  # one bad file must not stop the rest
                log.warning("Skipped %s: %s", w.name, e)
        if embs:
            prints[person.name] = normalise(np.mean(embs, axis=0))
            log.info("Voiceprint for %s from %d samples", person.name, len(embs))
    return prints


def identify(emb: np.ndarray, prints: dict[str, np.ndarray], threshold: float) -> tuple[str, dict[str, float]]:
    scores = {name: round(float(np.dot(emb, p)), 4) for name, p in prints.items()}
    if not scores:
        return "unknown", scores
    best = max(scores, key=scores.get)
    return (best if scores[best] >= threshold else "unknown"), scores


# ---------- shared state ----------

class State:
    def __init__(self, *, upstream: str, voices_dir: Path, log_dir: Path, threshold: float,
                 mode: str, record_speaker: str, record_samples: int,
                 embed: Optional[Callable[[bytes, int], np.ndarray]]):
        self.upstream = upstream
        self.voices_dir = voices_dir
        self.log_dir = log_dir
        self.threshold = threshold
        self.mode = mode
        self.record_speaker = record_speaker
        self.record_samples = record_samples
        self.recorded = 0
        self.embed = embed
        self.prints: dict[str, np.ndarray] = {}
        self.lock = asyncio.Lock()  # one embedding at a time

    def next_sample_path(self) -> Path:
        folder = self.voices_dir / self.record_speaker
        folder.mkdir(parents=True, exist_ok=True)
        n = len(list(folder.glob("*.wav"))) + 1
        while (folder / f"sample-{n:03d}.wav").exists():
            n += 1
        return folder / f"sample-{n:03d}.wav"

    def write_id(self, record: dict) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.log_dir / f"ids-{dt.date.today().isoformat()}.jsonl"
        with path.open("a") as f:
            f.write(json.dumps(record) + "\n")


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
            self.recording = self.state.mode == "record" and self.state.recorded < self.state.record_samples
            if not self.recording:
                await self._open_upstream(event)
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
            await self.client.disconnect()
            self.client = None
        await self.write_event(Transcript(text=text).event())  # words first, unchanged
        if self.state.embed and self.state.prints and self.buffer:
            asyncio.create_task(self._identify(bytes(self.buffer), self.rate))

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
        self.state.write_id({"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                             "speaker": who, "scores": scores, "seconds": seconds, "ms": ms})
        log.info("Speaker: %s %s (%.1f s audio, %d ms)", who, scores, seconds, ms)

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
        state.prints = await loop.run_in_executor(None, build_voiceprints, state.voices_dir, state.embed)


def make_info() -> Info:
    attribution = Attribution(name="Hearth", url="https://github.com/manfredsoderby/hearth")
    return Info(asr=[AsrProgram(
        name="voiceid", attribution=attribution, installed=True,
        description="Speaker ID proxy in front of the real speech-to-text", version="0.1.0",
        models=[AsrModel(name="voiceid", attribution=attribution, installed=True,
                         description="passes audio through", version="0.1.0", languages=["en"])])])


async def serve(state: State, uri: str) -> None:
    server = AsyncServer.from_uri(uri)
    info = make_info()
    log.info("Voice ID listening on %s, upstream %s, mode %s", uri, state.upstream, state.mode)
    await server.run(partial(Handler, state, info))


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(),
                        format="%(asctime)s %(levelname)s %(message)s")
    folder = Path("/share") / os.environ.get("VOICEID_FOLDER", "macshare/voiceid")
    if not folder.parent.is_dir() or not os.access(folder.parent, os.W_OK):
        log.warning("%s not reachable; using /share/voiceid-hub", folder)
        folder = Path("/share/voiceid-hub")
    state = State(
        upstream=os.environ.get("UPSTREAM", "tcp://core-whisper:10300"),
        voices_dir=folder / "voices", log_dir=folder,
        threshold=float(os.environ.get("THRESHOLD", "0.30")),
        mode=os.environ.get("MODE", "listen"),
        record_speaker=os.environ.get("RECORD_SPEAKER", "manfred").strip().lower(),
        record_samples=int(os.environ.get("RECORD_SAMPLES", "30")),
        embed=SpeechBrainEmbedder("/data/models"),
    )
    state.prints = build_voiceprints(state.voices_dir, state.embed)
    asyncio.run(serve(state, "tcp://0.0.0.0:10350"))


if __name__ == "__main__":
    main()
