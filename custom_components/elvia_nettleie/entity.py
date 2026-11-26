"""Felles grunnlag for entitetene."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ElviaCoordinator


class ElviaEntity(CoordinatorEntity[ElviaCoordinator]):
    """Entitet knyttet til malepunktet.

    Prisene gjelder per klokketime, men koordinatoren henter bare en gang i
    timen og ikke presis paa timeskiftet. Derfor skriver vi tilstanden paa
    nytt rett etter hvert timeskifte, uten aa spoerre API-et.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: ElviaCoordinator, key: str) -> None:
        """Sett opp entiteten."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.entry.unique_id or "elvia")},
            name="Elvia nettleie",
            manufacturer="Elvia AS",
            model=coordinator.data.get("tariff_title") if coordinator.data else None,
            configuration_url="https://www.elvia.no/min-side/",
        )

    async def async_added_to_hass(self) -> None:
        """Foelg timeskiftet i tillegg til koordinatoren."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(
                self.hass, self._async_hour_changed, minute=0, second=5
            )
        )

    @callback
    def _async_hour_changed(self, _now) -> None:
        """Ny time, ny pris - samme data."""
        self.async_write_ha_state()
