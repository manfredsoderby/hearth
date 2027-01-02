"""The local-brain agent (brain/agent/allegra_local) against a real Home Assistant core.
Needs: pip install pytest-homeassistant-custom-component
Run:   pytest -o asyncio_mode=auto tests/test_allegra_local.py"""
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.core import Context, SupportsResponse  # noqa: E402
from homeassistant.helpers import area_registry as ar, entity_registry as er, intent  # noqa: E402

AGENT = Path(__file__).resolve().parent.parent / "brain" / "agent"
sys.path.insert(0, str(AGENT))
REAL = conversation.async_converse


@pytest.fixture(autouse=True)
def enable_custom(enable_custom_integrations, aioclient_mock):
    import custom_components
    ours = str(AGENT / "custom_components")
    if ours not in custom_components.__path__:
        custom_components.__path__.append(ours)
    aioclient_mock.post("http://brain/v1/chat/completions", json={})  # the warm-up
    yield


async def setup(hass):
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    area = ar.async_get(hass).async_create("Living room")
    light = er.async_get(hass).async_get_or_create("light", "test", "1", suggested_object_id="lamp")
    er.async_get(hass).async_update_entity(light.entity_id, area_id=area.id)
    hass.states.async_set("light.lamp", "on", {"brightness": 255})
    entry = MockConfigEntry(domain="allegra_local", data={"fallback_agent": "conversation.claude", "brain_url": "http://brain"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def brain(answer, seen=None, fail=False):
    async def stream(self, messages):
        if seen is not None:
            seen.append(messages)
        if fail:
            raise TimeoutError
        for i in range(0, len(answer), 5):
            yield answer[i:i + 5]
    return patch("custom_components.allegra_local.conversation.AllegraLocalAgent.stream_brain", stream)


async def say(hass, text, cid=None):
    return await REAL(hass, text, cid, Context(), language="en", agent_id="conversation.allegra_local")


def speech(result):
    return result.response.speech["plain"]["speech"]


def answer(text, *acts):
    return json.dumps({"say": text, "actions": [{"name": n, "args": a} for n, a in acts]})


async def test_speaks_and_switches_the_light(hass):
    await setup(hass)
    calls = async_mock_service(hass, "light", "turn_on")
    seen = []
    with brain(answer("Dimming it now.", ("light_set", {"room": "living_room", "percent": 30})), seen):
        res = await say(hass, "a bit much in here")
    assert speech(res) == "Dimming it now."
    assert calls[0].data == {"entity_id": ["light.lamp"], "brightness_pct": 30}
    assert "living_room 100%" in seen[0][-1]["content"] and "living_room" in seen[0][0]["content"]


async def test_follow_up_carries_the_earlier_turn(hass):
    await setup(hass)
    seen = []
    with brain(answer("Pasta?"), seen):
        first = await say(hass, "what should we cook")
        await say(hass, "no eggs though", first.conversation_id)
    assert first.continue_conversation is True
    assert [m["role"] for m in seen[1]] == ["system", "user", "assistant", "user"]
    assert seen[1][1] == seen[0][1]      # sent again word for word, so it stays cached


async def test_brain_down_goes_to_claude(hass):
    await setup(hass)

    async def fake(hass_, text, cid, ctx, **kw):
        r = intent.IntentResponse(language="en")
        r.async_set_speech("Claude here.")
        return conversation.ConversationResult(response=r, conversation_id="c")

    with brain("", fail=True), patch.object(conversation, "async_converse", fake):
        res = await say(hass, "hello")
    assert speech(res) == "Claude here."


async def test_a_failed_action_is_owned_up_to(hass):
    await setup(hass)
    with brain(answer("Okay.", ("light_off", {"room": "attic"}))):
        res = await say(hass, "attic off")
    assert "couldn't do the light part" in speech(res)


def test_say_is_read_while_the_answer_is_still_coming():
    from custom_components.allegra_local.brain import Say
    raw = json.dumps({"say": 'He said "hi" \u00e9\U0001f600.\nBye', "actions": []})
    for size in (1, 3, 7):
        s = Say()
        got = "".join(s.feed(raw[i:i + size]) for i in range(0, len(raw), size))
        assert got == 'He said "hi" \u00e9\U0001f600.\nBye' and s.done


def tv_off(hass):
    er.async_get(hass).async_get_or_create("media_player", "androidtv_remote", "1", suggested_object_id="tv_4")
    hass.states.async_set("media_player.tv_4", "off")


async def test_a_miss_in_a_quiet_room_listens_once_more(hass):
    await setup(hass)
    tv_off(hass)
    with brain(answer("I didn't quite catch that.")):
        first = await say(hass, "mm the")
        second = await say(hass, "uh", first.conversation_id)
    assert speech(first) == "I didn't quite catch that?" and first.continue_conversation is True
    assert speech(second) == "I didn't quite catch that." and second.continue_conversation is False


async def test_a_miss_while_something_plays_stays_closed(hass):
    await setup(hass)
    tv_off(hass)
    hass.states.async_set("media_player.speaker", "playing", {"volume_level": 0.5})
    with brain(answer("I didn't quite catch that.")):
        res = await say(hass, "mm the")
    assert speech(res) == "I didn't quite catch that." and res.continue_conversation is False


async def test_words_that_only_start_like_a_miss_are_spoken(hass):
    await setup(hass)
    with brain(answer("I didn't know that.")):
        res = await say(hass, "omar can open doors")
    assert speech(res) == "I didn't know that."


async def test_tv_and_music_controls(hass):
    await setup(hass)
    tv = async_mock_service(hass, "script", "allegra_tv_control")
    sentences = []

    async def fake(hass_, text, cid, ctx, **kw):
        sentences.append(text)
        r = intent.IntentResponse(language="en")
        r.async_set_speech("I heard x, but found no match on Spotify." if text == "play x" else "Done")
        return conversation.ConversationResult(response=r, conversation_id="c")

    acts = (("tv", {"command": "volume up"}), ("music_next", {}), ("volume", {"level": 40}), ("music_play", {"query": "x"}),
            ("reminder_set", {"when": "8", "text": "water the plants"}))
    with brain(answer("Okay.", *acts)), patch.object(conversation, "async_converse", fake):
        res = await say(hass, "all of it")
    assert tv[0].data == {"action": "volume_up"}
    assert sentences == ["next song", "set the volume to 40", "play x", "remind me to water the plants at 8"]
    assert "no match on Spotify" in speech(res)


async def test_spelled_out_tv_reaches_the_model_as_tv(hass):
    tv_off(hass)
    seen = []
    await setup(hass)
    with brain(answer("Done.", ("tv", {"command": "pause"})), seen):
        async_mock_service(hass, "script", "allegra_tv_control")
        await say(hass, "Could you pause the T. V.?")
    sent = seen[0][-1]["content"]
    assert sent.endswith("Could you pause the TV?")
    assert "TV on" not in sent


def todo(hass, items):
    removed = async_mock_service(hass, "todo", "remove_item")

    async def get(call):
        return {call.data["entity_id"]: {"items": items}}
    hass.services.async_register("todo", "get_items", get, supports_response=SupportsResponse.ONLY)
    return removed


async def test_reads_the_shopping_list_and_never_guesses_what_to_remove(hass):
    await setup(hass)
    removed = todo(hass, [{"uid": "1", "summary": "Oat milk"}, {"uid": "2", "summary": "Milk"},
                          {"uid": "3", "summary": "Brown sugar"}, {"uid": "4", "summary": "Icing sugar"}])
    with brain(answer("", ("shopping_list", {}))):
        assert speech(await say(hass, "whats on the list")) == "On the shopping list: Oat milk, Milk, Brown sugar, Icing sugar."
    with brain(answer("Done.", ("shopping_remove", {"item": "milk"}))):
        await say(hass, "take the milk off")
    assert [c.data["item"] for c in removed] == ["2"]
    with brain(answer("", ("shopping_remove", {"item": "sugar"}))):
        assert speech(await say(hass, "take the sugar off")) == "Which one: Brown sugar, or Icing sugar?"
    assert len(removed) == 1


async def test_wake_up_is_set_through_the_home_script(hass):
    await setup(hass)
    calls = []

    async def wake(call):
        calls.append(call.data)
        return {"ok": True}
    hass.services.async_register("script", "allegra_wake_me", wake, supports_response=SupportsResponse.OPTIONAL)
    with brain(answer("I'll wake you at nine.", ("wake_me", {"time": "9:00"}))):
        assert speech(await say(hass, "wake me at nine")) == "I'll wake you at nine."
    assert calls[0] == {"time": "09:00", "replace": True}


async def test_looking_back_answers_from_the_journal(hass):
    await setup(hass)

    async def look(call):
        return {"result": "19:02 turned on the corridor light"}
    hass.services.async_register("script", "look_back", look, supports_response=SupportsResponse.ONLY)
    seen = []
    replies = iter([answer("Let me check.", ("look_back", {"query": "corridor"})), answer("Yes, at seven.")])

    async def stream(self, messages):
        seen.append(messages)
        yield next(replies)
    with patch("custom_components.allegra_local.conversation.AllegraLocalAgent.stream_brain", stream):
        spoken = speech(await say(hass, "did you turn on the corridor light"))
    assert " ".join(spoken.split()) == "Let me check. Yes, at seven."
    assert "19:02 turned on" in seen[1][-1]["content"]


async def test_a_long_talk_starts_over_instead_of_sliding(hass):
    await setup(hass)
    seen, cid = [], None
    with brain(answer("Yes."), seen):
        for i in range(9):
            cid = (await say(hass, f"sentence {i}", cid)).conversation_id
    sizes = [len(m) for m in seen]
    assert sizes == [2, 4, 6, 8, 10, 12, 14, 4, 6]
    for before, after in zip(seen, seen[1:]):   # each request only adds to the one before, except at the reset
        assert after[:len(before)] == before or len(after) == 4


async def test_suggests_tests_and_learns_only_after_a_yes(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    await setup(hass)
    agent = hass.data["conversation"].get_entity("conversation.allegra_local")
    with brain(answer("I didn't quite catch that.")):
        first = await say(hass, "you play oja cat")
    with brain(answer("Playing Doja Cat.")):
        await say(hass, "no, it's doja cat", first.conversation_id)   # a miss only counts when someone follows it up
    agent.used = float("-inf")

    async def ask(system, text, schema):
        if "worth_it" in schema["properties"]:
            return {"lesson": "oja cat means Doja Cat.", "action": "music_play", "worth_it": True}
        good = "oja cat means" in system and "oja" in text
        return {"actions": [{"name": "music_play"}] if good else []}
    agent.ask = ask
    agent.warm = AsyncMock()
    await hass.services.async_call("allegra_local", "review", {"entity_id": "conversation.allegra_local"}, blocking=True)
    assert "oja cat means" not in agent.instructions(agent.rooms())
    assert speech(await say(hass, "Approve suggestion one.")) == "Learned it."
    assert "- oja cat means Doja Cat." in agent.instructions(agent.rooms())
    assert (tmp_path / "allegra_local" / "learned.md").read_text() == "- oja cat means Doja Cat.\n"
    assert speech(await say(hass, "approve all")) == "I have no suggestions waiting."


async def test_claude_gets_the_whole_question_not_just_google_that(hass):
    await setup(hass)
    asked = []

    async def fake(hass_, text, cid, ctx, **kw):
        if kw.get("agent_id") == "conversation.allegra_local":
            return await REAL(hass_, text, cid, ctx, **kw)
        asked.append(text)
        response = intent.IntentResponse(language="en")
        response.async_set_speech("It opens at nine.")
        return conversation.ConversationResult(response=response)
    with patch("homeassistant.components.conversation.async_converse", fake), brain(
            answer("Looking.", ("ask_claude", {"question": "Search the web: when does the library open?"}))):
        await say(hass, "google that")
    assert asked == ["Search the web: when does the library open?"]
