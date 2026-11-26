"""Konfigurasjonsflyt for Elvia Nettleie."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    ConfigEntry,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ElviaAuthError, ElviaClient, ElviaError
from .const import (
    CONF_API_KEY,
    CONF_METERING_POINT_ID,
    CONF_NORGESPRIS_RATE,
    CONF_PRICE_AREA,
    CONF_PRICE_ENTITY,
    CONF_SCHEME,
    CONF_SUPPORT_THRESHOLD,
    CONF_TOKEN,
    DEFAULT_NORGESPRIS_RATE,
    DEFAULT_PRICE_AREA,
    DEFAULT_SUPPORT_THRESHOLD,
    PRICE_AREAS,
    DOMAIN,
    SCHEME_NORGESPRIS,
    SCHEME_SPOT,
    SCHEMES,
)

STEP_USER = vol.Schema(
    {
        vol.Required(CONF_API_KEY): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
        vol.Required(CONF_METERING_POINT_ID): selector.TextSelector(),
        vol.Required(CONF_TOKEN): selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.PASSWORD, multiline=True
            )
        ),
    }
)


def _options_schema(current: dict[str, Any]) -> vol.Schema:
    """Skjema for innstillinger."""
    return vol.Schema(
        {
            vol.Required(
                CONF_SCHEME,
                default=current.get(CONF_SCHEME, SCHEME_NORGESPRIS),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=SCHEMES,
                    translation_key="scheme",
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(
                CONF_PRICE_ENTITY,
                description={
                    "suggested_value": current.get(CONF_PRICE_ENTITY)
                },
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Required(
                CONF_NORGESPRIS_RATE,
                default=current.get(
                    CONF_NORGESPRIS_RATE, DEFAULT_NORGESPRIS_RATE
                ),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=500, step=0.1, unit_of_measurement="øre/kWh",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_PRICE_AREA,
                default=current.get(CONF_PRICE_AREA, DEFAULT_PRICE_AREA),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=PRICE_AREAS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_SUPPORT_THRESHOLD,
                default=current.get(
                    CONF_SUPPORT_THRESHOLD, DEFAULT_SUPPORT_THRESHOLD
                ),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0, max=500, step=0.1, unit_of_measurement="øre/kWh",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


class ElviaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ta imot legitimasjon og sjekk at den virker."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Forste steg."""
        errors: dict[str, str] = {}

        if user_input is not None:
            mpid = user_input[CONF_METERING_POINT_ID].strip()
            await self.async_set_unique_id(mpid)
            self._abort_if_unique_id_configured()

            client = ElviaClient(
                async_get_clientsession(self.hass),
                user_input[CONF_API_KEY].strip(),
                mpid,
                user_input[CONF_TOKEN].strip(),
            )
            try:
                tariff_key = await client.verify()
            except ElviaAuthError:
                errors["base"] = "invalid_auth"
            except ElviaError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=f"Elvia nettleie ({tariff_key})",
                    data={
                        CONF_API_KEY: user_input[CONF_API_KEY].strip(),
                        CONF_METERING_POINT_ID: mpid,
                        CONF_TOKEN: user_input[CONF_TOKEN].strip(),
                    },
                    options={CONF_SCHEME: SCHEME_NORGESPRIS},
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> ElviaOptionsFlow:
        """Innstillingsflyt."""
        return ElviaOptionsFlow()


class ElviaOptionsFlow(OptionsFlow):
    """Innstillinger for stotteordning og spotpriskilde."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Vis og lagre innstillinger."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(dict(self.config_entry.options)),
        )
