"""Sensorer for Elvia Nettleie."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import ElviaConfigEntry
from .const import (
    CONF_NORGESPRIS_RATE,
    CONF_PRICE_ENTITY,
    CONF_SCHEME,
    CONF_SUPPORT_THRESHOLD,
    DEFAULT_NORGESPRIS_RATE,
    DEFAULT_SUPPORT_THRESHOLD,
    NORGESPRIS_BINDING_END,
    NORGESPRIS_MONTHLY_CAP_KWH,
    SCHEME_NORGESPRIS,
    SUPPORT_COVERAGE,
    TOKEN_WARN_DAYS,
    VAT_RATE,
)
from .coordinator import ElviaCoordinator
from .entity import ElviaEntity

ORE_PER_KWH = "øre/kWh"
KWH_PER_HOUR = "kWh/h"
NOK_PER_MONTH = "kr/mnd"
NOK_PER_HOUR = "kr/time"

LEVEL_NAMES = {"CHEAP": "Billig", "EXPENSIVE": "Dyr", "NORMAL": "Normal"}


def _ore(value: float | None) -> float | None:
    """kr/kWh fra API-et til ore/kWh, som er maaten prisene snakkes om."""
    return None if value is None else round(value * 100, 3)


@dataclass(frozen=True, kw_only=True)
class ElviaSensorDescription(SensorEntityDescription):
    """Beskrivelse med utregning."""

    value_fn: Callable[[ElviaCoordinator], Any]
    attrs_fn: Callable[[ElviaCoordinator], dict[str, Any]] | None = None


# --- nettleie -------------------------------------------------------------


def _energy_now(coordinator: ElviaCoordinator) -> float | None:
    entry = coordinator.current_hour()
    return _ore((entry or {}).get("energyPrice", {}).get("total"))


def _energy_now_ex_vat(coordinator: ElviaCoordinator) -> float | None:
    entry = coordinator.current_hour()
    return _ore((entry or {}).get("energyPrice", {}).get("totalExVat"))


def _energy_next(coordinator: ElviaCoordinator) -> float | None:
    entry = coordinator.next_hour()
    return _ore((entry or {}).get("energyPrice", {}).get("total"))


def _energy_level(coordinator: ElviaCoordinator) -> str | None:
    level = coordinator.energy_level(coordinator.current_hour())
    raw = level.get("level")
    return LEVEL_NAMES.get(raw, raw) if raw else None


def _energy_level_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    level = coordinator.energy_level(coordinator.current_hour())
    entry = coordinator.current_hour() or {}
    return {
        "sesong": level.get("season"),
        "avgifter_ore": _ore(level.get("taxes")),
        "energi_uten_avgift_ore": _ore(level.get("energyExTaxes")),
        "helligdag": entry.get("isPublicHoliday"),
        "timenavn": entry.get("shortName"),
    }


def _hours_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    """Hele dognets priser, saa de kan tegnes i et diagram."""
    data = coordinator.data or {}

    def serialise(hours: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {
                "start": hour.get("startTime"),
                "ore": _ore((hour.get("energyPrice") or {}).get("total")),
            }
            for hour in hours
        ]

    return {
        "i_dag": serialise(data.get("hours_today") or []),
        "i_morgen": serialise(data.get("hours_tomorrow") or []),
        "i_morgen_publisert": bool(data.get("hours_tomorrow")),
    }


# --- kapasitetsledd -------------------------------------------------------


def _capacity_step(coordinator: ElviaCoordinator) -> str | None:
    capacity = (coordinator.data or {}).get("capacity") or {}
    low, high = capacity.get("value_min"), capacity.get("value_max")
    if low is None:
        return None
    if high is None:
        return f"over {low:.0f} kWh/h"
    return f"{low:.0f}-{high:.0f} kWh/h"


def _capacity_monthly(coordinator: ElviaCoordinator) -> float | None:
    return ((coordinator.data or {}).get("capacity") or {}).get("monthly_total")


def _capacity_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    capacity = (coordinator.data or {}).get("capacity") or {}
    return {
        "uten_mva": capacity.get("monthly_total_ex_vat"),
        "avgifter": capacity.get("monthly_taxes"),
        "per_time": capacity.get("hour_price"),
        "neste_trinn": capacity.get("next_level_info"),
        "neste_trinn_kr": capacity.get("next_monthly_total"),
        "beskrivelse": capacity.get("level_info"),
    }


def _capacity_hourly(coordinator: ElviaCoordinator) -> float | None:
    return ((coordinator.data or {}).get("capacity") or {}).get("hour_price")


def _capacity_headroom(coordinator: ElviaCoordinator) -> float | None:
    headroom = ((coordinator.data or {}).get("capacity") or {}).get("headroom")
    return None if headroom is None else round(headroom, 3)


def _capacity_headroom_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    capacity = (coordinator.data or {}).get("capacity") or {}
    return {
        "naa_trinn_kr": capacity.get("monthly_total"),
        "neste_trinn": capacity.get("next_level_info"),
        "neste_trinn_kr": capacity.get("next_monthly_total"),
        "okning_kr": (
            capacity["next_monthly_total"] - capacity["monthly_total"]
            if capacity.get("next_monthly_total") is not None
            and capacity.get("monthly_total") is not None
            else None
        ),
    }


# --- maksimaltimer --------------------------------------------------------


def _maxhours_average(coordinator: ElviaCoordinator) -> float | None:
    average = ((coordinator.data or {}).get("max_hours") or {}).get("average")
    return None if average is None else round(average, 3)


def _maxhours_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    maxhours = (coordinator.data or {}).get("max_hours") or {}
    return {
        "timer": [
            {
                "start": hour["start"].isoformat() if hour.get("start") else None,
                "kwh": hour.get("value"),
                "godkjent": hour.get("verified"),
            }
            for hour in maxhours.get("hours") or []
        ],
        "beregnet": maxhours.get("calculated"),
        "fra": maxhours.get("from"),
        "til": maxhours.get("to"),
        "forrige_maaned_snitt": maxhours.get("previous_average"),
    }


def _maxhour_n(index: int) -> Callable[[ElviaCoordinator], float | None]:
    def getter(coordinator: ElviaCoordinator) -> float | None:
        hours = ((coordinator.data or {}).get("max_hours") or {}).get("hours") or []
        return hours[index]["value"] if len(hours) > index else None

    return getter


def _maxhour_n_attrs(index: int) -> Callable[[ElviaCoordinator], dict[str, Any]]:
    def getter(coordinator: ElviaCoordinator) -> dict[str, Any]:
        hours = ((coordinator.data or {}).get("max_hours") or {}).get("hours") or []
        if len(hours) <= index:
            return {}
        hour = hours[index]
        return {
            "tidspunkt": hour["start"].isoformat() if hour.get("start") else None,
            "godkjent": hour.get("verified"),
        }

    return getter


# --- forbruk --------------------------------------------------------------


def _consumption_latest(coordinator: ElviaCoordinator) -> float | None:
    latest = ((coordinator.data or {}).get("consumption") or {}).get("latest")
    return (latest or {}).get("value")


def _consumption_latest_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    consumption = (coordinator.data or {}).get("consumption") or {}
    latest = consumption.get("latest") or {}
    return {
        "time_start": latest["start"].isoformat() if latest.get("start") else None,
        "godkjent": latest.get("verified"),
        "oppdatert_til": consumption.get("to_hour"),
        "opplosning_min": consumption.get("resolution"),
    }


def _consumption_today(coordinator: ElviaCoordinator) -> float | None:
    return ((coordinator.data or {}).get("consumption") or {}).get("today_total")


def _consumption_today_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    consumption = (coordinator.data or {}).get("consumption") or {}
    return {
        "antall_timer": consumption.get("hours"),
        "oppdatert_til": consumption.get("to_hour"),
        "denne_maneden_kwh": consumption.get("month_total"),
        "norgespris_tak_kwh_mnd": NORGESPRIS_MONTHLY_CAP_KWH,
    }


# --- Norgespris-korreksjon -------------------------------------------------


def _korreksjon(coordinator: ElviaCoordinator) -> float | None:
    korr = (coordinator.data or {}).get("korreksjon") or {}
    return korr.get("total") if korr.get("available") else None


def _korreksjon_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    korr = (coordinator.data or {}).get("korreksjon") or {}
    total, kwh = korr.get("total"), korr.get("kwh")
    return {
        "forbruk_kwh": kwh,
        "snitt_ore_kwh": (
            round(total / kwh * 100, 2) if total is not None and kwh else None
        ),
        "timer": korr.get("hours"),
        "timer_med_pris": korr.get("priced_hours"),
        "fullstendig": korr.get("complete"),
        "dekning": korr.get("coverage"),
        "over_taket": korr.get("capped"),
        "igjen_til_taket_kwh": korr.get("cap_left"),
        "prisomrade": korr.get("area"),
        "per_dag": korr.get("per_day"),
        "forklaring": "Anslag. Elvia oppgir ikke korreksjonen i API-et; den "
        "regnes her av timesforbruket og spotprisen. Etterprovd mot november "
        "2026: 0,3 % fra Elvias eget tall.",
    }


# --- token ----------------------------------------------------------------


def _token_days(coordinator: ElviaCoordinator) -> int | None:
    expiry = (coordinator.data or {}).get("token_expiry")
    if not expiry:
        return None
    return (expiry - dt_util.utcnow()).days


def _token_attrs(coordinator: ElviaCoordinator) -> dict[str, Any]:
    expiry = (coordinator.data or {}).get("token_expiry")
    days = _token_days(coordinator)
    return {
        "utloper": expiry.isoformat() if expiry else None,
        "maa_fornyes_snart": days is not None and days <= TOKEN_WARN_DAYS,
        "fornyes_ved": "Manuell BankID-innlogging hos Elvia. Det finnes "
        "ingen fornyelse i API-et.",
    }


SENSORS: tuple[ElviaSensorDescription, ...] = (
    ElviaSensorDescription(
        key="energiledd_naa",
        native_unit_of_measurement=ORE_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:transmission-tower",
        value_fn=_energy_now,
        attrs_fn=_hours_attrs,
    ),
    ElviaSensorDescription(
        key="energiledd_uten_mva",
        native_unit_of_measurement=ORE_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_registry_enabled_default=False,
        icon="mdi:transmission-tower",
        value_fn=_energy_now_ex_vat,
    ),
    ElviaSensorDescription(
        key="energiledd_neste_time",
        native_unit_of_measurement=ORE_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:clock-fast",
        value_fn=_energy_next,
    ),
    ElviaSensorDescription(
        key="energiledd_nivaa",
        icon="mdi:stairs",
        value_fn=_energy_level,
        attrs_fn=_energy_level_attrs,
    ),
    ElviaSensorDescription(
        key="kapasitetsledd_trinn",
        icon="mdi:stairs-box",
        value_fn=_capacity_step,
        attrs_fn=_capacity_attrs,
    ),
    ElviaSensorDescription(
        key="kapasitetsledd_maaned",
        native_unit_of_measurement=NOK_PER_MONTH,
        icon="mdi:cash-multiple",
        suggested_display_precision=0,
        value_fn=_capacity_monthly,
        attrs_fn=_capacity_attrs,
    ),
    ElviaSensorDescription(
        key="kapasitetsledd_time",
        native_unit_of_measurement=NOK_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        entity_registry_enabled_default=False,
        icon="mdi:cash-clock",
        value_fn=_capacity_hourly,
    ),
    ElviaSensorDescription(
        key="kapasitetsledd_margin",
        native_unit_of_measurement=KWH_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:arrow-expand-up",
        value_fn=_capacity_headroom,
        attrs_fn=_capacity_headroom_attrs,
    ),
    ElviaSensorDescription(
        key="snitt_makstimer",
        native_unit_of_measurement=KWH_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:chart-timeline-variant",
        value_fn=_maxhours_average,
        attrs_fn=_maxhours_attrs,
    ),
    ElviaSensorDescription(
        key="makstime_1",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Ingen state_class med vilje. HA avviser MEASUREMENT sammen med
        # device_class ENERGY og godtar bare TOTAL/TOTAL_INCREASING, men begge
        # betyr "maalerstand som akkumulerer". Disse er ikke maalere: makstime_N
        # er N-te element i manedens makstimeliste (det kan bli fortrengt og
        # endre seg), og forbruk_siste_time er en enkelt times verdi. A sette
        # en total-klasse for a bli kvitt advarselen ville gitt statistikk som
        # tolker hver endring som forbruk. Uten state_class er de rene
        # avlesninger, som er det de er. forbruk_i_dag like under er en ekte
        # akkumulering og har derfor TOTAL.
        suggested_display_precision=3,
        icon="mdi:numeric-1-circle",
        value_fn=_maxhour_n(0),
        attrs_fn=_maxhour_n_attrs(0),
    ),
    ElviaSensorDescription(
        key="makstime_2",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Ingen state_class, av samme grunn som makstime_1 over.
        suggested_display_precision=3,
        icon="mdi:numeric-2-circle",
        value_fn=_maxhour_n(1),
        attrs_fn=_maxhour_n_attrs(1),
    ),
    ElviaSensorDescription(
        key="makstime_3",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Ingen state_class, av samme grunn som makstime_1 over.
        suggested_display_precision=3,
        icon="mdi:numeric-3-circle",
        value_fn=_maxhour_n(2),
        attrs_fn=_maxhour_n_attrs(2),
    ),
    ElviaSensorDescription(
        key="forbruk_siste_time",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Ingen state_class, av samme grunn som makstime_1 over.
        suggested_display_precision=3,
        icon="mdi:counter",
        value_fn=_consumption_latest,
        attrs_fn=_consumption_latest_attrs,
    ),
    ElviaSensorDescription(
        key="forbruk_i_dag",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        icon="mdi:counter",
        value_fn=_consumption_today,
        attrs_fn=_consumption_today_attrs,
    ),
    ElviaSensorDescription(
        key="norgespris_korreksjon",
        # Ikke device_class MONETARY: den krever en ISO 4217-kode ("NOK"),
        # og med "kr" avviser HA entiteten uten at noe annet ryker. Resten
        # av integrasjonen oppgir kroner pa samme maate, uten device_class.
        native_unit_of_measurement="kr",
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        icon="mdi:piggy-bank",
        value_fn=_korreksjon,
        attrs_fn=_korreksjon_attrs,
    ),
    ElviaSensorDescription(
        key="token_utloper_om",
        native_unit_of_measurement="d",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:key-alert",
        value_fn=_token_days,
        attrs_fn=_token_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElviaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sett opp sensorene."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        ElviaSensor(coordinator, description) for description in SENSORS
    ]
    entities.extend(
        (
            NorgesprisAdjustment(coordinator, entry),
            SupportAlternative(coordinator, entry),
            SchemeAdvantage(coordinator, entry),
            NorgesprisBinding(coordinator, entry),
        )
    )
    async_add_entities(entities)


class ElviaSensor(ElviaEntity, SensorEntity):
    """Sensor som leser en ferdig utregnet verdi fra koordinatoren."""

    entity_description: ElviaSensorDescription

    def __init__(
        self, coordinator: ElviaCoordinator, description: ElviaSensorDescription
    ) -> None:
        """Sett opp."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Verdien."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Tilleggsdata."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator)


class PriceDerivedSensor(ElviaEntity, SensorEntity):
    """Sensor som regner paa spotprisen i tillegg til nettleien.

    Spotprisen kommer fra en annen integrasjon, saa denne foelger den
    entiteten og ikke bare koordinatoren.
    """

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = ORE_PER_KWH
    _attr_suggested_display_precision = 2

    def __init__(
        self, coordinator: ElviaCoordinator, entry: ElviaConfigEntry, key: str
    ) -> None:
        """Sett opp."""
        super().__init__(coordinator, key)
        self._entry = entry

    @property
    def _price_entity(self) -> str | None:
        return self._entry.options.get(CONF_PRICE_ENTITY)

    @property
    def _norgespris(self) -> float:
        return float(
            self._entry.options.get(CONF_NORGESPRIS_RATE, DEFAULT_NORGESPRIS_RATE)
        )

    @property
    def _threshold(self) -> float:
        return float(
            self._entry.options.get(
                CONF_SUPPORT_THRESHOLD, DEFAULT_SUPPORT_THRESHOLD
            )
        )

    def _spot_ore_incl_vat(self) -> float | None:
        """Spotpris i ore/kWh inkl. mva, uansett hvilken enhet kilden bruker."""
        entity_id = self._price_entity
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable", ""):
            return None
        try:
            value = float(state.state)
        except (TypeError, ValueError):
            return None
        unit = (state.attributes.get("unit_of_measurement") or "").lower()
        # Kilder oppgir enten ore/kWh eller kr/kWh. Gjett ikke - les enheten.
        if "øre" in unit or "ore" in unit:
            return value
        if "nok" in unit or "kr" in unit:
            return value * 100
        # Ukjent enhet. Et tall under 20 er nesten sikkert kroner.
        return value * 100 if value < 20 else value

    async def async_added_to_hass(self) -> None:
        """Foelg spotpriskilden ogsaa."""
        await super().async_added_to_hass()
        if entity_id := self._price_entity:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [entity_id], self._async_price_changed
                )
            )

    @callback
    def _async_price_changed(self, _event) -> None:
        """Spotprisen endret seg."""
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """Utilgjengelig uten en spotpriskilde, heller enn feil tall."""
        return super().available and self._spot_ore_incl_vat() is not None

    def _support_ore(self) -> float | None:
        """Hva stromstotten ville gitt, i ore/kWh inkl. mva.

        (spotpris eks. mva - terskel) * 90 % * 1,25, aldri negativ.
        """
        spot = self._spot_ore_incl_vat()
        if spot is None:
            return None
        spot_ex_vat = spot / VAT_RATE
        over = spot_ex_vat - self._threshold
        if over <= 0:
            return 0.0
        return round(over * SUPPORT_COVERAGE * VAT_RATE, 3)


class NorgesprisAdjustment(PriceDerivedSensor):
    """Justeringen nettselskapet gjor paa nettleiefakturaen.

    Med Norgespris betaler du markedspris til stromleverandoren, og
    nettselskapet justerer nettleiefakturaen slik at du ender paa den faste
    prisen. Positiv verdi = penger tilbake.
    """

    _attr_icon = "mdi:cash-refund"

    def __init__(self, coordinator, entry) -> None:
        """Sett opp."""
        super().__init__(coordinator, entry, "norgespris_justering")

    @property
    def native_value(self) -> float | None:
        """Differansen mellom spotpris og Norgespris."""
        spot = self._spot_ore_incl_vat()
        if spot is None:
            return None
        return round(spot - self._norgespris, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Hva som ligger bak tallet."""
        return {
            "spotpris_ore": self._spot_ore_incl_vat(),
            "norgespris_ore": self._norgespris,
            "kilde": self._price_entity,
            "forklaring": "Positiv verdi betyr at nettselskapet krediterer "
            "differansen paa nettleiefakturaen.",
        }


class SupportAlternative(PriceDerivedSensor):
    """Hva stromstotten ville gitt i denne timen.

    Norgespris er et alternativ til stromstotten, ikke et tillegg. Denne
    sensoren er sammenligningsgrunnlaget, ikke en stotte du faar.
    """

    _attr_icon = "mdi:hand-coin"

    def __init__(self, coordinator, entry) -> None:
        """Sett opp."""
        super().__init__(coordinator, entry, "stromstotte_alternativ")

    @property
    def native_value(self) -> float | None:
        """Beregnet stromstotte."""
        return self._support_ore()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Forutsetningene, siden terskelen endres aarlig."""
        scheme = self._entry.options.get(CONF_SCHEME, SCHEME_NORGESPRIS)
        return {
            "terskel_ore_eks_mva": self._threshold,
            "dekningsgrad": SUPPORT_COVERAGE,
            "gjelder_for_deg": scheme != SCHEME_NORGESPRIS,
            "forklaring": (
                "Du staar paa Norgespris, saa dette er ikke stotte du "
                "mottar - det er hva spotavtale med stromstotte ville gitt."
                if scheme == SCHEME_NORGESPRIS
                else "Beregnet stromstotte for denne timen."
            ),
        }


class SchemeAdvantage(PriceDerivedSensor):
    """Hvor mye Norgespris er bedre enn spot med stromstotte, i ore/kWh.

    Positiv verdi = Norgespris er billigst. Dette er tallet som avgjor om
    bindingen bor fornyes.
    """

    _attr_icon = "mdi:scale-balance"

    def __init__(self, coordinator, entry) -> None:
        """Sett opp."""
        super().__init__(coordinator, entry, "norgespris_fordel")

    @property
    def native_value(self) -> float | None:
        """Spot etter stotte minus Norgespris."""
        spot = self._spot_ore_incl_vat()
        support = self._support_ore()
        if spot is None or support is None:
            return None
        return round((spot - support) - self._norgespris, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Begge alternativene, slik de ble regnet ut."""
        spot = self._spot_ore_incl_vat()
        support = self._support_ore()
        effective = None if spot is None or support is None else round(spot - support, 3)
        return {
            "spot_etter_stotte_ore": effective,
            "norgespris_ore": self._norgespris,
            "billigst": (
                None
                if effective is None
                else ("Norgespris" if effective > self._norgespris else "Spotpris")
            ),
            "forklaring": "Gjelder timen vi er i, ikke et snitt. "
            "Vurder over tid for aa avgjore bindingen.",
        }


class NorgesprisBinding(ElviaEntity, SensorEntity):
    """Dager til bindingstiden for Norgespris loper ut.

    Bindingen gaar til 31.12.2026 og det finnes ingen vedtatt ordning etter
    det. Uten denne sensoren er det ingenting som minner om at valget maa
    tas paa nytt.
    """

    _attr_icon = "mdi:calendar-clock"
    _attr_native_unit_of_measurement = "d"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, entry) -> None:
        """Sett opp."""
        super().__init__(coordinator, "norgespris_bindingstid")
        self._entry = entry
        self._end = date.fromisoformat(NORGESPRIS_BINDING_END)

    @property
    def available(self) -> bool:
        """Alltid tilgjengelig; den teller en kalender, ikke API-data."""
        return True

    @property
    def native_value(self) -> int:
        """Dager igjen."""
        return (self._end - dt_util.now().date()).days

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Datoen og hva som skjer."""
        return {
            "utloper": NORGESPRIS_BINDING_END,
            "ordning": self._entry.options.get(CONF_SCHEME, SCHEME_NORGESPRIS),
            "maanedstak_kwh": NORGESPRIS_MONTHLY_CAP_KWH,
            "merknad": "Ingen ordning er vedtatt etter 31.12.2026. "
            "Valget mellom Norgespris og spotpris maa tas paa nytt.",
        }
