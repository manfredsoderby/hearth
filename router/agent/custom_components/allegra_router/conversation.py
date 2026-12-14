"""The conversation agent: Router first, Claude for whatever the Router cannot answer."""
from __future__ import annotations

import asyncio
import logging

import aiohttp

from homeassistant.components import conversation
from homeassistant.components.conversation import ConversationEntity, ConversationInput, ConversationResult
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import ulid as ulid_util

from .const import CONF_FALLBACK, CONF_ROUTER_URL, DEFAULT_ROUTER_URL, DOMAIN, ROUTE_TIMEOUT

_LOGGER = logging.getLogger(__name__)
SORRY = "Sorry, I can't reach my brain right now."


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AllegraRouterAgent(entry)])


def speak(language: str, text: str, conversation_id: str | None, more: bool = False) -> ConversationResult:
    response = intent.IntentResponse(language=language)
    response.async_set_speech(text)
    return ConversationResult(response=response, conversation_id=conversation_id or ulid_util.ulid_now(),
                              continue_conversation=more)


def speech_of(result: ConversationResult) -> str:
    try:
        return (result.response.speech.get("plain", {}).get("speech") or "").strip()
    except AttributeError:
        return ""


class AllegraRouterAgent(ConversationEntity):
    _attr_has_entity_name = False
    _attr_name = "Allegra Router"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self._warned = False

    @property
    def supported_languages(self):
        return MATCH_ALL

    @property
    def router_url(self) -> str:
        return str(self.entry.data.get(CONF_ROUTER_URL) or DEFAULT_ROUTER_URL).rstrip("/")

    @property
    def fallback(self) -> str:
        return self.entry.data[CONF_FALLBACK]

    async def async_process(self, user_input: ConversationInput) -> ConversationResult:
        decision = await self.route(user_input.text)
        language = user_input.language
        cid = user_input.conversation_id
        if decision:
            stage = decision.get("stage")
            if stage == "ask" and decision.get("question"):
                return speak(language, decision["question"], cid, more=True)
            if stage in ("action", "data", "search") and decision.get("handled") and decision.get("answer"):
                return speak(language, decision["answer"], cid, more=bool(decision.get("offer_more")))
        return await self.ask_claude(user_input)

    async def route(self, text: str) -> dict | None:
        """The Router's decision, or None when it is down, slow, or not serving (then Claude gets it, as before)."""
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(f"{self.router_url}/route", json={"text": text},
                                    timeout=aiohttp.ClientTimeout(total=ROUTE_TIMEOUT)) as r:
                if r.status != 200:
                    raise aiohttp.ClientError(f"HTTP {r.status}")
                decision = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            if not self._warned:
                _LOGGER.warning("Router not reachable (%s); sending everything to Claude until it is", e)
                self._warned = True
            return None
        if not isinstance(decision, dict):
            return None
        if decision.get("serving") is False:
            if not self._warned:
                _LOGGER.warning("The Router app is in observe mode, so it answers nothing. "
                                "Set its mode to serve; until then everything goes to Claude.")
                self._warned = True
            return None
        self._warned = False
        return decision

    async def ask_claude(self, user_input: ConversationInput) -> ConversationResult:
        if self.fallback == self.entity_id:
            return speak(user_input.language, SORRY, user_input.conversation_id)
        try:
            result = await conversation.async_converse(
                self.hass, user_input.text, user_input.conversation_id, user_input.context,
                language=user_input.language, agent_id=self.fallback, device_id=user_input.device_id,
                satellite_id=user_input.satellite_id, extra_system_prompt=user_input.extra_system_prompt)
        except Exception as e:  # noqa: BLE001 - the voice must always answer
            _LOGGER.warning("Claude agent %s failed: %s", self.fallback, e)
            return speak(user_input.language, SORRY, user_input.conversation_id)
        answer = speech_of(result)
        if answer and result.response.response_type != intent.IntentResponseType.ERROR:
            self.hass.async_create_background_task(self.learn(user_input.text, answer), "allegra_router_learn")
            short = await self.brief(user_input.text, answer)
            if short:     # a long answer: the first sentence now, "Want to hear more?", the rest if she is told yes
                return speak(user_input.language, short, result.conversation_id or user_input.conversation_id, more=True)
        return result

    async def brief(self, text: str, answer: str) -> str | None:
        """The Router's short version of a long answer (it keeps the rest for "yes"), or None to say it all as it is."""
        try:
            async with async_get_clientsession(self.hass).post(
                    f"{self.router_url}/brief", json={"text": text, "answer": answer},
                    timeout=aiohttp.ClientTimeout(total=ROUTE_TIMEOUT)) as r:
                if r.status != 200:
                    return None
                res = await r.json(content_type=None)
        except Exception:  # noqa: BLE001 - the voice must always answer; no short version just means the whole answer
            return None
        if isinstance(res, dict) and res.get("serving") and res.get("offer_more") and res.get("answer"):
            return str(res["answer"])
        return None

    async def learn(self, text: str, answer: str) -> None:
        """Hand Claude's answer to the Router, which lets the Cache decide whether it may be remembered."""
        try:
            await async_get_clientsession(self.hass).post(
                f"{self.router_url}/learn", json={"text": text, "answer": answer, "source": "Claude"},
                timeout=aiohttp.ClientTimeout(total=5))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
