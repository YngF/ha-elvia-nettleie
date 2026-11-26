"""Elvia Nettleie - nettleie, maksimaltimer og stotteordning som sensorer."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .coordinator import ElviaCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

type ElviaConfigEntry = ConfigEntry[ElviaCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: ElviaConfigEntry) -> bool:
    """Sett opp integrasjonen fra en konfigurasjonsoppforing."""
    coordinator = ElviaCoordinator(hass, entry, async_get_clientsession(hass))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElviaConfigEntry) -> bool:
    """Ta ned integrasjonen."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: ElviaConfigEntry) -> None:
    """Last paa nytt naar innstillingene endres."""
    await hass.config_entries.async_reload(entry.entry_id)
