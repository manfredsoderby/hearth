"""Vera: Allegra's voice as a Wyoming text-to-speech service for Home Assistant.

Pocket TTS (Kyutai, standard ~100M model). Voice: Vera, made from cleaned recordings of VCTK speaker p229
(CSTR VCTK Corpus 0.92, University of Edinburgh, CC BY 4.0); Kyutai's original "vera" preset is the fallback.
Speaks sentence by sentence and streams audio as it is generated, so her first sound comes about
0.15 s after the first sentence arrives, whatever its length. Supports Home Assistant's streaming
mode (text arrives while Claude is still writing) and the plain one (whole text at once).
"""

import argparse
import asyncio
import csv
import logging
import os
import re
import threading
import time
from functools import partial
from pathlib import Path

import numpy as np
import torch
from normalize import normalize, unheard
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.tts import Synthesize, SynthesizeChunk, SynthesizeStart, SynthesizeStop, SynthesizeStopped

log = logging.getLogger("vera")

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
CALM_LINES = re.compile(r"^(timer|alarm|reminder|done|okay|ok|set|turned|lights)\b", re.IGNORECASE)
MAX_CHARS = 1000          # about a minute of speech; a runaway reply stops at the last whole sentence before this
SENTENCE_TIMEOUT = 30.0   # seconds; a sentence that takes longer is abandoned and logged


class Leveler:
    """A gentle speech compressor, streaming in 10 ms blocks with state kept across a reply.
    Loud moments (the hot start of a sentence, an over-loud line) are turned down;
    normal speech passes almost unchanged. No look-ahead, so it adds no delay."""

    def __init__(self, rate: int, threshold_db: float = -24.0, ratio: float = 3.0,
                 attack_s: float = 0.005, release_s: float = 0.150, makeup_db: float = 3.4):
        self.block = max(1, int(rate * 0.010))
        self.thr, self.ratio = threshold_db, ratio
        self.a_att = np.exp(-0.010 / attack_s)
        self.a_rel = np.exp(-0.010 / release_s)
        self.makeup = makeup_db
        self.gr = 0.0      # current gain reduction in dB
        self.gain = 1.0

    def process(self, audio: np.ndarray) -> np.ndarray:
        out = np.empty_like(audio)
        for i in range(0, len(audio), self.block):
            b = audio[i:i + self.block]
            db = 20 * np.log10(float(np.sqrt(np.mean(b * b))) + 1e-9)
            want = max(0.0, (db - self.thr) * (1 - 1 / self.ratio))
            k = self.a_att if want > self.gr else self.a_rel
            self.gr = k * self.gr + (1 - k) * want
            g = 10 ** ((self.makeup - self.gr) / 20)
            out[i:i + self.block] = b * np.linspace(self.gain, g, len(b), endpoint=False, dtype=np.float32)
            self.gain = g
        return out


class Voice:
    """The model, loaded once and kept warm. One sentence is made at a time (the model isn't thread-safe)."""

    def __init__(self, voice: str, temp: float, temp_calm: float, int8: bool, threads: int, level: bool = True,
                 quiet_unheard: bool = True):
        from pocket_tts import TTSModel

        began = time.perf_counter()
        # int8 uses Pocket TTS's own recipe: attention and feed-forward layers only, the rest stays full precision
        self.model = TTSModel.load_model(language="english", quantize=int8)
        torch.set_num_threads(threads)  # Pocket TTS sets 1 on import; 1 is also fastest for this model
        self.state = self.model.get_state_for_audio_prompt(voice)
        self.rate = self.model.sample_rate
        self.temp, self.temp_calm = temp, temp_calm
        self.level = level  # even out loudness (tames the hot start of sentences)
        self.quiet_unheard = quiet_unheard
        self.lock = threading.Lock()
        self.stream_sentence("Ready.", lambda _: None, threading.Event())  # warm-up, so the first real reply isn't slow
        log.info("Voice %s ready in %.1f s (int8=%s, threads=%d)", voice, time.perf_counter() - began, int8, threads)

    def stream_sentence(self, text: str, emit, stop: threading.Event, leveler=None) -> tuple:
        """Makes one sentence, handing each audio chunk (16-bit PCM bytes) to emit as soon as it exists.
        Returns (seconds to first chunk, seconds of audio, seconds taken)."""
        with self.lock:
            self.model.temp = self.temp_calm if CALM_LINES.match(text.strip()) else self.temp
            began, first, samples = time.perf_counter(), None, 0
            for chunk in self.model.generate_audio_stream(self.state, text, stop=stop):
                if first is None:
                    first = time.perf_counter() - began
                audio = chunk.numpy().astype("float32").reshape(-1)
                samples += audio.size
                if stop.is_set():  # the listener hung up
                    break
                if leveler is not None:
                    audio = leveler.process(audio)
                emit((np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes())
                if time.perf_counter() - began > SENTENCE_TIMEOUT:
                    log.warning("Sentence abandoned after %.0f s: %r", SENTENCE_TIMEOUT, text[:80])
                    stop.set()
                    break
            return first or 0.0, samples / self.rate, time.perf_counter() - began


class Timings:
    """One line per reply in timings.csv, so speed and problems can be checked over time."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def add(self, mode, chars, sentences, first_audio, audio_s, synth_s):
        with self.lock:
            new = not self.path.exists()
            with self.path.open("a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "mode", "chars", "sentences", "first_audio_s", "audio_s", "synth_s", "speed_x"])
                w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S"), mode, chars, sentences, f"{first_audio:.3f}",
                            f"{audio_s:.2f}", f"{synth_s:.2f}", f"{(audio_s / synth_s) if synth_s else 0:.2f}"])


class Handler(AsyncEventHandler):
    def __init__(self, info: Info, voice: Voice, timings: Timings, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.info, self.voice, self.timings = info, voice, timings
        self.streaming = False
        self.buffer = ""
        self.reply = None  # stats for the reply being spoken
        self.last_streamed = None  # text of the last streamed reply, so a late duplicate isn't spoken twice

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self.info.event())
            return True
        try:
            if SynthesizeStart.is_type(event.type):
                self.streaming, self.buffer, self.last_streamed = True, "", ""
                await self._begin("stream")
            elif SynthesizeChunk.is_type(event.type) and self.streaming:
                text = SynthesizeChunk.from_event(event).text
                self.buffer += text
                self.last_streamed += text
                await self._speak_complete_sentences()
            elif SynthesizeStop.is_type(event.type) and self.streaming:
                if self.buffer.strip():
                    await self._speak(self.buffer)
                self.buffer = ""
                await self._end()
                await self.write_event(SynthesizeStopped().event())
                self.streaming = False
            elif Synthesize.is_type(event.type):
                text = Synthesize.from_event(event).text
                if self.streaming or (self.last_streamed is not None and same(text, self.last_streamed)):
                    return True  # Home Assistant also sends the whole text while streaming it: already spoken
                await self._begin("whole")
                for sentence in split_sentences(text):
                    await self._speak(sentence)
                await self._end()
        except (ConnectionError, BrokenPipeError):
            log.info("Listener hung up mid-reply; stopped speaking")
            return False
        except Exception as error:  # never leave Home Assistant waiting: report and finish the reply
            log.exception("Speech failed")
            await self.write_event(Error(text=str(error), code=error.__class__.__name__).event())
            return False
        return True

    async def _begin(self, mode):
        self.reply = {"mode": mode, "chars": 0, "sentences": 0, "first": None, "audio": 0.0, "synth": 0.0,
                      "start": time.perf_counter(),
                      "leveler": Leveler(self.voice.rate) if self.voice.level else None}
        if mode == "whole":
            await self.write_event(AudioStart(rate=self.voice.rate, width=2, channels=1).event())

    async def _speak_complete_sentences(self):
        while True:
            match = SENTENCE_END.search(self.buffer)
            if not match:
                return
            sentence, self.buffer = self.buffer[:match.start()], self.buffer[match.end():]
            await self._speak(sentence)

    async def _speak(self, sentence: str):
        sentence = sentence.strip()
        # "I didn't quite catch that" at the start of a reply is not said aloud: a moment of silence instead.
        # Anything after it (a guess, a question) is still spoken.
        if self.voice.quiet_unheard and not self.reply["chars"] and unheard(sentence):
            log.info("Nothing understood: staying quiet")
            await self._silence()
            return
        if sentence:
            spoken = normalize(sentence)   # numbers, times, money and symbols as words
            if spoken != sentence:
                log.debug("Normalised %r -> %r", sentence, spoken)
            sentence = spoken
        if not sentence:
            return
        if self.reply["chars"] + len(sentence) > MAX_CHARS:
            if not self.reply.get("capped"):
                log.warning("Reply longer than %d characters: the rest is not spoken", MAX_CHARS)
                self.reply["capped"] = True
            return
        loop = asyncio.get_running_loop()
        chunks: asyncio.Queue = asyncio.Queue()
        emit = lambda pcm: loop.call_soon_threadsafe(chunks.put_nowait, pcm)
        if self.streaming:  # streaming mode: each sentence is its own audio-start/stop, as in wyoming-piper
            await self.write_event(AudioStart(rate=self.voice.rate, width=2, channels=1).event())
        stop = threading.Event()
        job = loop.run_in_executor(None, self.voice.stream_sentence, sentence, emit, stop, self.reply["leveler"])
        try:
            while not (job.done() and chunks.empty()):
                try:
                    pcm = await asyncio.wait_for(chunks.get(), timeout=0.05)
                except asyncio.TimeoutError:
                    continue
                if self.reply["first"] is None:
                    self.reply["first"] = time.perf_counter() - self.reply["start"]
                await self.write_event(AudioChunk(rate=self.voice.rate, width=2, channels=1, audio=pcm).event())
        except BaseException:
            stop.set()  # stop making audio nobody will hear
            await asyncio.shield(job)
            raise
        _, audio_s, synth_s = await job
        if self.streaming:
            await self.write_event(AudioStop().event())
        self.reply["chars"] += len(sentence)
        self.reply["sentences"] += 1
        self.reply["audio"] += audio_s
        self.reply["synth"] += synth_s

    async def _silence(self, seconds: float = 0.1):
        """A little silent audio, so a reply that says nothing is still a well-formed reply."""
        if self.streaming:
            await self.write_event(AudioStart(rate=self.voice.rate, width=2, channels=1).event())
        pcm = bytes(2 * int(self.voice.rate * seconds))
        await self.write_event(AudioChunk(rate=self.voice.rate, width=2, channels=1, audio=pcm).event())
        if self.streaming:
            await self.write_event(AudioStop().event())

    async def _end(self):
        if self.reply["mode"] == "whole":
            await self.write_event(AudioStop().event())
        r = self.reply
        self.timings.add(r["mode"], r["chars"], r["sentences"], r["first"] or 0.0, r["audio"], r["synth"])
        log.info("Spoke %d sentences, %.1f s of audio, first sound after %.2f s, %.1fx real time",
                 r["sentences"], r["audio"], r["first"] or 0.0, (r["audio"] / r["synth"]) if r["synth"] else 0)


def same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def split_sentences(text: str):
    return [s for s in SENTENCE_END.split(text.strip()) if s.strip()]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--uri", default="tcp://0.0.0.0:10210")
    env = lambda name, default: os.environ.get(name) or default  # unset or empty: use the default
    p.add_argument("--voice", default=env("VERA_VOICE", "vera"))  # a preset name or a .safetensors voice file
    p.add_argument("--temp", type=float, default=float(env("VERA_TEMP", "0.7")))
    p.add_argument("--temp-calm", type=float, default=float(env("VERA_TEMP_CALM", "0.5")))
    p.add_argument("--int8", action="store_true", default=env("VERA_INT8", "false") == "true")
    p.add_argument("--threads", type=int, default=int(env("VERA_THREADS", "1")))
    p.add_argument("--data", default=env("VERA_DATA", "/data"))
    p.add_argument("--no-level", action="store_true", default=env("VERA_LEVEL", "true") != "true")
    p.add_argument("--say-unheard", action="store_true", default=env("VERA_SAY_UNHEARD", "false") == "true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Path(a.data).mkdir(parents=True, exist_ok=True)

    voice = Voice(a.voice, a.temp, a.temp_calm, a.int8, a.threads, level=not a.no_level,
                  quiet_unheard=not a.say_unheard)
    info = Info(tts=[TtsProgram(
        name="vera", description="Allegra's voice (Pocket TTS, Vera)",
        attribution=Attribution(name="Kyutai Pocket TTS; voice derived from CSTR VCTK Corpus 0.92, University of Edinburgh (CC BY 4.0)",
                                url="https://github.com/kyutai-labs/pocket-tts"),
        installed=True, version="1.4.0", supports_synthesize_streaming=True,
        voices=[TtsVoice(name="vera", description="Vera", attribution=Attribution(
            name="VCTK corpus, speaker p229 (CC BY 4.0)", url="https://datashare.ed.ac.uk/handle/10283/3443"),
            installed=True, version=None, languages=["en"])])])
    timings = Timings(Path(a.data) / "timings.csv")
    log.info("Listening on %s", a.uri)
    asyncio.run(AsyncServer.from_uri(a.uri).run(partial(Handler, info, voice, timings)))


if __name__ == "__main__":
    main()
