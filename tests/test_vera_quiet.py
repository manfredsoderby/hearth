"""Vera stays quiet on "I didn't quite catch that". Needs wyoming and numpy; the voice model is faked."""
import asyncio
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vera"))
sys.modules.setdefault("torch", types.ModuleType("torch"))  # only the real voice uses it

import vera_wyoming as vera  # noqa: E402
from wyoming.audio import AudioChunk, AudioStart, AudioStop  # noqa: E402
from wyoming.tts import Synthesize, SynthesizeChunk, SynthesizeStart, SynthesizeStop  # noqa: E402


class FakeVoice:
    rate, level, quiet_unheard = 24000, False, True

    def __init__(self):
        self.said = []

    def stream_sentence(self, text, emit, stop, leveler=None):
        self.said.append(text)
        emit(b"\x01\x00" * 10)
        return 0.0, 0.1, 0.1


def run(events, quiet=True):
    voice, sent = FakeVoice(), []
    voice.quiet_unheard = quiet
    handler = vera.Handler.__new__(vera.Handler)
    handler.voice, handler.streaming, handler.buffer, handler.reply, handler.last_streamed = voice, False, "", None, None
    handler.timings = types.SimpleNamespace(add=lambda *a: None)

    async def write(event):
        sent.append(event)

    handler.write_event = write

    async def go():
        for event in events:
            await handler.handle_event(event)

    asyncio.run(go())
    return voice.said, sent


def whole(text, **kw):
    return run([Synthesize(text=text).event()], **kw)


def test_whole_reply_is_silent_but_well_formed():
    for text in ("I didn't quite catch that.", "I didn’t quite catch what you said.", "I didn't quite catch that?"):
        said, sent = whole(text)
        assert said == []
        assert [e.type for e in sent] == [AudioStart(1, 2, 1).event().type, AudioChunk(1, 2, 1, b"").event().type,
                                          AudioStop().event().type]
        assert set(AudioChunk.from_event(sent[1]).audio) == {0}


def test_what_follows_is_still_said():
    said, _ = whole("I didn't quite catch that. Did you mean sleep?")
    assert said == ["Did you mean sleep?"]


def test_other_sentences_are_said():
    assert whole("I didn't catch that train.")[0] == ["I didn't catch that train."]
    assert whole("Okay. I didn't quite catch that.")[0] == ["Okay.", "I didn't quite catch that."]


def test_can_be_turned_off():
    assert whole("I didn't quite catch that.", quiet=False)[0] == ["I didn't quite catch that."]


def test_streamed_reply():
    said, sent = run([SynthesizeStart().event(), SynthesizeChunk(text="I didn't quite ").event(),
                      SynthesizeChunk(text="catch that.").event(), SynthesizeStop().event()])
    assert said == []
    assert sent[-1].type == "synthesize-stopped"
