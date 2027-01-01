"""Setup form: where the model is, and which Claude agent backs it up."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import selector

from .const import CONF_FALLBACK, CONF_URL, DEFAULT_URL, DOMAIN


class AllegraLocalFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors = {}
        if user_input is not None:
            if user_input[CONF_FALLBACK] == "conversation.home_assistant":
                errors[CONF_FALLBACK] = "needs_claude"
            else:
                user_input[CONF_URL] = user_input[CONF_URL].strip().rstrip("/")
                return self.async_create_entry(title="Allegra Local", data=user_input)
        return self.async_show_form(step_id="user", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_FALLBACK): selector.EntitySelector(selector.EntitySelectorConfig(domain="conversation")),
            vol.Required(CONF_URL, default=DEFAULT_URL): str,
        }))
