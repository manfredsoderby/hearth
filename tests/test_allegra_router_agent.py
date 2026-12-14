"""The voice connector (router/agent/allegra_router) against a real Home Assistant core.
Needs: pip install pytest-homeassistant-custom-component
Run:   pytest -o asyncio_mode=auto tests/test_allegra_router_agent.py"""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from homeassistant.components import conversation  # noqa: E402
from homeassistant.helpers import intent  # noqa: E402

AGENT = Path(__file__).resolve().parent.parent / "router" / "agent"
sys.path.insert(0, str(AGENT))      # makes router/agent/custom_components/allegra_router importable as a custom integration
REAL = conversation.async_converse
ROUTER = "http://2cc80adb-router:8099"


@pytest.fixture(autouse=True)
def enable_custom(enable_custom_integrations):
    import custom_components            # the test package may have claimed the name first: add our folder to it
    ours = str(AGENT / "custom_components")
    if ours not in custom_components.__path__:
        custom_components.__path__.append(ours)
    yield


def claude_result(text, ctype=None):
    r = intent.IntentResponse(language="en")
    r.async_set_speech(text)
    return conversation.ConversationResult(response=r, conversation_id="c1")


async def setup(hass):
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    entry = MockConfigEntry(domain="allegra_router", data={"fallback_agent": "conversation.claude", "router_url": ROUTER})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def say(hass, text):
    return await REAL(hass, text, None, hass.data.get("ctx") or __import__("homeassistant.core").core.Context(),
                                             language="en", agent_id="conversation.allegra_router")


def speech(result):
    return result.response.speech["plain"]["speech"]


async def test_local_answer_does_not_call_claude(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "data", "answer": "It's 19:05.", "handled": True, "serving": True})
    await setup(hass)
    with patch.object(conversation, "async_converse", wraps=conversation.async_converse) as spy:
        res = await say(hass, "what time is it")
    assert speech(res) == "It's 19:05."
    assert all(c.kwargs.get("agent_id") != "conversation.claude" for c in spy.call_args_list)


async def test_ask_keeps_listening(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "ask", "question": "Sorry, did you say banana?", "handled": True, "serving": True})
    await setup(hass)
    res = await say(hass, "banana")
    assert speech(res) == "Sorry, did you say banana?" and res.continue_conversation is True


async def test_claude_stage_goes_to_claude_and_learns(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "claude", "handled": False, "serving": True})
    aioclient_mock.post(f"{ROUTER}/learn", json={"stored": True})
    await setup(hass)
    calls = []

    async def fake(hass_, text, cid, ctx, **kw):
        if kw.get("agent_id") == "conversation.claude":
            calls.append(text)
            return claude_result("Why did the chicken cross the road?")
        return await REAL(hass_, text, cid, ctx, **kw)

    with patch.object(conversation, "async_converse", fake), patch("homeassistant.components.conversation.async_converse", fake):
        res = await say(hass, "tell me a joke")
    await hass.async_block_till_done()
    assert calls == ["tell me a joke"] and "chicken" in speech(res)
    assert any(str(c[1]).endswith("/learn") for c in aioclient_mock.mock_calls)


async def test_cut_answer_offers_more_and_keeps_listening(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "search", "answer": "Paris. Want to hear more?", "handled": True,
                                                 "offer_more": True, "serving": True})
    await setup(hass)
    res = await say(hass, "capital of france")
    assert speech(res) == "Paris. Want to hear more?" and res.continue_conversation is True


async def test_long_claude_answer_is_cut_by_the_router(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "claude", "handled": False, "serving": True})
    aioclient_mock.post(f"{ROUTER}/learn", json={"stored": False})
    aioclient_mock.post(f"{ROUTER}/brief", json={"answer": "Because of scattering. Want to hear more?", "offer_more": True,
                                                 "serving": True})
    await setup(hass)

    async def fake(hass_, text, cid, ctx, **kw):
        return claude_result("Because of scattering. " + "More detail. " * 30)

    with patch("homeassistant.components.conversation.async_converse", fake):
        res = await say(hass, "why is the sky blue")
    await hass.async_block_till_done()
    assert speech(res) == "Because of scattering. Want to hear more?" and res.continue_conversation is True
    learned = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/learn")]
    assert learned and "More detail" in learned[0][2]["answer"]     # the cache gets the whole answer


async def test_short_claude_answer_is_left_alone(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "claude", "handled": False, "serving": True})
    aioclient_mock.post(f"{ROUTER}/learn", json={})
    aioclient_mock.post(f"{ROUTER}/brief", json={"answer": "Sure.", "offer_more": False, "serving": True})
    await setup(hass)

    async def fake(hass_, text, cid, ctx, **kw):
        return claude_result("Sure.")

    with patch("homeassistant.components.conversation.async_converse", fake):
        res = await say(hass, "hello there")
    assert speech(res) == "Sure." and res.continue_conversation is False


@pytest.mark.parametrize("failure", ["down", "observe"])
async def test_router_down_or_observe_means_claude(hass, aioclient_mock, failure):
    if failure == "down":
        import aiohttp
        aioclient_mock.post(f"{ROUTER}/route", exc=aiohttp.ClientError("down"))
    else:
        aioclient_mock.post(f"{ROUTER}/route", json={"stage": "data", "answer": "x", "handled": True, "serving": False})
    aioclient_mock.post(f"{ROUTER}/learn", json={})
    await setup(hass)

    async def fake(hass_, text, cid, ctx, **kw):
        return claude_result("from claude")

    with patch("homeassistant.components.conversation.async_converse", fake):
        res = await say(hass, "hello there")
    assert speech(res) == "from claude"


async def test_claude_failure_still_answers(hass, aioclient_mock):
    aioclient_mock.post(f"{ROUTER}/route", json={"stage": "claude", "handled": False, "serving": True})
    await setup(hass)

    async def boom(*a, **k):
        raise ValueError("Agent conversation.claude not found")

    with patch("homeassistant.components.conversation.async_converse", boom):
        res = await say(hass, "tell me a joke")
    assert "can't reach my brain" in speech(res)


async def test_setup_form(hass):
    from homeassistant.data_entry_flow import FlowResultType
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    r = await hass.config_entries.flow.async_init("allegra_router", context={"source": "user"})
    assert r["type"] == FlowResultType.FORM
    bad = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"fallback_agent": "conversation.home_assistant", "router_url": ROUTER})
    assert bad["errors"] == {"fallback_agent": "needs_claude"}
    ok = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"fallback_agent": "conversation.claude", "router_url": ROUTER + "/"})
    assert ok["type"] == FlowResultType.CREATE_ENTRY and ok["data"]["router_url"] == ROUTER
