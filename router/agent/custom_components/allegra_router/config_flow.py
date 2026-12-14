"""Setup form: where the Router is, and which Claude agent gets what the Router cannot answer."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import CONF_FALLBACK, CONF_ROUTER_URL, DEFAULT_ROUTER_URL, DOMAIN


def schema(defaults: dict) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_FALLBACK, default=defaults.get(CONF_FALLBACK, vol.UNDEFINED)): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="conversation")),
        vol.Required(CONF_ROUTER_URL, default=defaults.get(CONF_ROUTER_URL, DEFAULT_ROUTER_URL)): str,
    })


class AllegraRouterFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input is not None:
            if user_input[CONF_FALLBACK] == "conversation.home_assistant":
                errors[CONF_FALLBACK] = "needs_claude"
            else:
                user_input[CONF_ROUTER_URL] = user_input[CONF_ROUTER_URL].strip().rstrip("/")
                return self.async_create_entry(title="Allegra Router", data=user_input)
        return self.async_show_form(step_id="user", data_schema=schema(user_input or {}), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return AllegraRouterOptions()


class AllegraRouterOptions(OptionsFlow):
    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_ROUTER_URL] = user_input[CONF_ROUTER_URL].strip().rstrip("/")
            self.hass.config_entries.async_update_entry(self.config_entry, data={**self.config_entry.data, **user_input})
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="init", data_schema=schema(dict(self.config_entry.data)))
