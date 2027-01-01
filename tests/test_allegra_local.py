"""The local-brain agent (brain/agent/allegra_local) against a real Home Assistant core.
Needs: pip install pytest-homeassistant-custom-component
Run:   pytest -o asyncio_mode=auto tests/test_allegra_local.py"""
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.core import Context  # noqa: E402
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
    assert "living_room on 100%" in seen[0][-1]["content"] and "living_room" in seen[0][0]["content"]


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


async def test_tv_control_runs_the_script(hass, aioclient_mock):
    await setup(hass)
    calls = async_mock_service(hass, "script", "allegra_tv_control")
    answer = json.dumps({"say": "Next one.", "actions": [{"name": "tv_control", "args": {"action": "next"}}]})
    with brain(answer):
        result = await say(hass, "switch the song on the telly")
    assert [c.data for c in calls] == [{"action": "next"}]
    assert "Sorry" not in result.response.speech["plain"]["speech"]
