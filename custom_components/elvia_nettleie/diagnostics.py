"""Diagnostikk for Elvia Nettleie. Legitimasjon tas aldri med."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import ElviaConfigEntry
from .const import CONF_METERING_POINT_ID


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ElviaConfigEntry
) -> dict[str, Any]:
    """Gi ut tilstand uten nokkel, token eller malepunkt-ID."""
    coordinator = entry.runtime_data
    data = dict(coordinator.data or {})
    data.pop("energy_levels", None)
    return {
        "oppsett": {
            "ordning": entry.options.get("scheme"),
            "spotpriskilde": entry.options.get("price_entity"),
            "malepunkt_oppgitt": bool(entry.data.get(CONF_METERING_POINT_ID)),
        },
        "siste_henting_ok": coordinator.last_update_success,
        "data": data,
    }
