"""Tilgjengelighetsvakt for Elvia Nettleie.

Spor alltid hva stille svikt ser ut som. Her ser den slik ut at
prissensorene holder en gammel verdi mens API-et er nede, og ingenting
sier noe. Denne sensoren sier det.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ElviaConfigEntry
from .entity import ElviaEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElviaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sett opp vakten."""
    async_add_entities([ElviaAvailability(entry.runtime_data)])


class ElviaAvailability(ElviaEntity, BinarySensorEntity):
    """Sier fra naar nettleiedata ikke kommer inn."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator) -> None:
        """Sett opp."""
        super().__init__(coordinator, "datafeil")

    @property
    def available(self) -> bool:
        """Vakten selv er alltid tilgjengelig, ellers kan den ikke varsle."""
        return True

    @property
    def is_on(self) -> bool:
        """Sann naar siste henting feilet."""
        return not self.coordinator.last_update_success

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Hvorfor, og naar det sist gikk bra."""
        data = self.coordinator.data or {}
        return {
            "sist_hentet": data.get("fetched"),
            "siste_feil": str(self.coordinator.last_exception)
            if self.coordinator.last_exception
            else None,
            "tariff": data.get("tariff_key"),
        }
