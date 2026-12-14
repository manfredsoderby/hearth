"""Allegra Router: a conversation agent that sends each sentence through the Router app first.

Home Assistant's voice pipeline has one conversation-agent slot. This integration fills it: the Router decides
(local action, local data, search, ask), and anything it cannot answer goes on to the Claude agent chosen in
the setup. If the Router is down or not in serve mode, everything goes straight to Claude, as before.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

PLATFORMS = ["conversation"]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
