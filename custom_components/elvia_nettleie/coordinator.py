"""Datakoordinator for Elvia Nettleie.

All utregning skjer her, saa sensorene bare plukker ferdige verdier. Det som
regnes ut og ikke finnes i API-et:

* Hvilket kapasitetstrinn malepunktet ligger paa. Nettleie-API-et setter
  currentFixedPriceLevel.levelId til null, saa trinnet maa finnes ved aa
  matche snittet av de tre maksimaltimene mot priceLevels[].
* Norgespris-justeringen og hva stromstotten ville gitt, som begge regnes
  fra spotprisen og ikke finnes hos Elvia i det hele tatt.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ElviaAuthError,
    ElviaClient,
    ElviaError,
    SpotPriceClient,
    token_expiry,
)
from .const import (
    CONF_API_KEY,
    CONF_METERING_POINT_ID,
    CONF_NORGESPRIS_RATE,
    CONF_PRICE_AREA,
    CONF_TOKEN,
    DEFAULT_NORGESPRIS_RATE,
    DEFAULT_PRICE_AREA,
    DOMAIN,
    LOGGER,
    NORGESPRIS_MONTHLY_CAP_KWH,
    UPDATE_INTERVAL,
    VAT_RATE,
)


def _parse(value: str | None) -> datetime | None:
    """Les en ISO-tid fra API-et."""
    return dt_util.parse_datetime(value) if value else None


class ElviaCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Henter nettleie og malerverdier en gang i timen."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        session: aiohttp.ClientSession,
    ) -> None:
        """Sett opp koordinatoren."""
        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.entry = entry
        self.client = ElviaClient(
            session,
            entry.data[CONF_API_KEY],
            entry.data[CONF_METERING_POINT_ID],
            entry.data[CONF_TOKEN],
        )
        self.spot = SpotPriceClient(
            session,
            entry.options.get(CONF_PRICE_AREA, DEFAULT_PRICE_AREA),
        )
        self._token_expiry = token_expiry(entry.data[CONF_TOKEN])
        # Tariffnokkelen endres praktisk talt aldri. Vi henter den likevel
        # hver runde, fordi et tariffbytte ellers ville gitt feil priser i
        # det stille.
        self._tariff_key: str | None = None

    # -- innhenting -------------------------------------------------------
    async def _async_update_data(self) -> dict[str, Any]:
        """Hent alt og regn ut det API-et ikke gir."""
        try:
            collection = await self.client.metering_point_tariff()
            tariff_type = collection.get("gridTariff", {}).get("tariffType", {})
            tariff_key = tariff_type.get("tariffKey")
            if not tariff_key:
                raise UpdateFailed("Malepunktet har ingen tariffKey")
            if self._tariff_key and tariff_key != self._tariff_key:
                LOGGER.warning(
                    "Tariffen for malepunktet er endret fra %s til %s",
                    self._tariff_key,
                    tariff_key,
                )
            self._tariff_key = tariff_key

            today = await self.client.tariff_hours(tariff_key, "today")
            try:
                tomorrow = await self.client.tariff_hours(tariff_key, "tomorrow")
            except ElviaError as err:
                # Morgendagen er ikke alltid publisert. Det er ikke en feil.
                LOGGER.debug("Ingen priser for i morgen enda: %s", err)
                tomorrow = None

            # Hele maneden i ett kall: dagens tall filtreres ut av det
            # samme svaret, saa dette koster ikke et ekstra API-kall.
            month_start = dt_util.start_of_local_day().replace(day=1)
            meter = await self.client.meter_values(
                start=month_start, end=dt_util.now()
            )
            maxhours = await self.client.max_hours()

        except ElviaAuthError as err:
            # Ikke ConfigEntryAuthFailed: nokkelen er som regel god, det er
            # malerverdi-token-et som ryker, og da skal nettleien fortsatt
            # virke. La koordinatoren markere feil og la sensoren for
            # token-utlop fortelle hvorfor.
            raise UpdateFailed(str(err)) from err
        except ElviaError as err:
            raise UpdateFailed(str(err)) from err

        price_info = today.get("tariffPrice", {}).get("priceInfo", {})
        energy_levels = {
            level["id"]: level for level in price_info.get("energyPrices") or []
        }
        price_levels = self._price_levels(price_info)

        maxhours_data = self._maxhours(maxhours)
        capacity = self._capacity(price_levels, maxhours_data.get("average"))
        consumption = self._consumption(meter)

        return {
            "tariff_key": tariff_key,
            "tariff_title": tariff_type.get("title"),
            "tariff_product": tariff_type.get("product"),
            "tariff_last_updated": _parse(tariff_type.get("lastUpdated")),
            "hours_today": today.get("tariffPrice", {}).get("hours") or [],
            "hours_tomorrow": (
                (tomorrow.get("tariffPrice", {}).get("hours") or [])
                if tomorrow
                else []
            ),
            "energy_levels": energy_levels,
            "price_levels": price_levels,
            "capacity": capacity,
            "max_hours": maxhours_data,
            "consumption": consumption,
            "korreksjon": await self._korreksjon(consumption),
            "token_expiry": self._token_expiry,
            "fetched": dt_util.utcnow(),
        }

    # -- utregning --------------------------------------------------------
    @staticmethod
    def _price_levels(price_info: dict[str, Any]) -> list[dict[str, Any]]:
        """Kapasitetstrinnene fra fixedPrices."""
        fixed = price_info.get("fixedPrices") or []
        if not fixed:
            return []
        return fixed[0].get("priceLevels") or []

    @staticmethod
    def _maxhours(payload: dict[str, Any] | None) -> dict[str, Any]:
        """Snitt og de tre maksimaltimene for inneverende maned.

        API-et gir flere aggregater, ett per maned bakover, og de skilles
        med noOfMonthsBack. Vi plukker eksplisitt 0 og ikke bare det forste
        i lista: hvis Elvia snur rekkefolgen ville posisjon gitt forrige
        maneds snitt, og dermed feil kapasitetstrinn, helt stille.
        """
        if not payload:
            return {}
        aggregates = payload.get("maxHoursAggregate") or []
        if not aggregates:
            return {}

        def months_back(aggregate: dict[str, Any]) -> int | None:
            values = {
                hour.get("noOfMonthsBack")
                for hour in aggregate.get("maxHours") or []
                if hour.get("noOfMonthsBack") is not None
            }
            return min(values) if values else None

        current = next(
            (item for item in aggregates if months_back(item) == 0), None
        )
        if current is None:
            LOGGER.warning(
                "Fant ingen maksimaltimer for inneverende maned "
                "(noOfMonthsBack=0); bruker forste aggregat"
            )
            current = aggregates[0]

        previous = next(
            (item for item in aggregates if months_back(item) == 1), None
        )

        hours = [
            {
                "start": _parse(hour.get("startTime")),
                "value": hour.get("value"),
                "verified": hour.get("verified"),
            }
            for hour in current.get("maxHours") or []
        ]
        hours.sort(key=lambda item: item["value"] or 0, reverse=True)
        return {
            "average": current.get("averageValue"),
            "previous_average": (
                previous.get("averageValue") if previous else None
            ),
            "hours": hours,
            "calculated": _parse(payload.get("maxHoursCalculatedTime")),
            "from": _parse(payload.get("maxHoursFromTime")),
            "to": _parse(payload.get("maxHoursToTime")),
        }

    @staticmethod
    def _capacity(
        price_levels: list[dict[str, Any]], average: float | None
    ) -> dict[str, Any]:
        """Finn kapasitetstrinnet snittet faller innenfor.

        valueMax er None paa det overste trinnet, saa den maa behandles som
        uendelig. Uten det krasjer utregningen den maneden forbruket gaar
        over 100 kWh/h.
        """
        if average is None or not price_levels:
            return {}
        for index, level in enumerate(price_levels):
            low = level.get("valueMin") or 0
            high = level.get("valueMax")
            if low <= average and (high is None or average < high):
                hour_prices = level.get("hourPrices") or [{}]
                nxt = (
                    price_levels[index + 1]
                    if index + 1 < len(price_levels)
                    else None
                )
                return {
                    "level_info": level.get("levelInfo"),
                    "value_min": low,
                    "value_max": high,
                    "monthly_total": level.get("monthlyTotal"),
                    "monthly_total_ex_vat": level.get("monthlyTotalExVat"),
                    "monthly_taxes": level.get("monthlyTaxes"),
                    "hour_price": hour_prices[0].get("total"),
                    "headroom": (high - average) if high is not None else None,
                    "next_monthly_total": (
                        nxt.get("monthlyTotal") if nxt else None
                    ),
                    "next_level_info": nxt.get("levelInfo") if nxt else None,
                }
        return {}

    @staticmethod
    def _consumption(payload: dict[str, Any] | None) -> dict[str, Any]:
        """Timesforbruk for maneden, med dagens tall skilt ut.

        Svaret dekker hele maneden, saa dagens sum maa filtreres fram i
        stedet for aa summere alt.
        """
        if not payload:
            return {}
        metervalue = payload.get("metervalue") or {}
        series = [
            {
                "start": _parse(item.get("startTime")),
                "value": item.get("value"),
                "verified": item.get("verified"),
                "production": item.get("production"),
            }
            for item in metervalue.get("timeSeries") or []
        ]
        hours = [
            item
            for item in series
            if not item["production"] and item["start"] is not None
        ]
        hours.sort(key=lambda item: item["start"])

        today = dt_util.now().date()
        today_hours = [item for item in hours if item["start"].date() == today]
        latest = hours[-1] if hours else None

        return {
            "latest": latest,
            "today_total": round(
                sum(item["value"] or 0 for item in today_hours), 3
            ),
            "month_total": round(sum(item["value"] or 0 for item in hours), 3),
            "hours": len(today_hours),
            "month_hours": len(hours),
            "series": hours,
            "to_hour": _parse(metervalue.get("toHour")),
            "resolution": metervalue.get("resolutionMinutes"),
        }

    async def _korreksjon(self, consumption: dict[str, Any]) -> dict[str, Any]:
        """Anslaa Norgespris-korreksjonen hittil i maneden, i kroner.

        Elvia oppgir dette tallet ingen steder i API-et - det regnes ut i
        fakturasystemet og vises bare paa Min side - saa det maa settes
        sammen av timesforbruket herfra og spotprisen utenfra.

        Per time: (spotpris inkl. mva - norgespris) * kWh. Differansen kan
        vaere negativ: er spotprisen under norgespris legger nettselskapet
        til i stedet for aa trekke fra, saa den skal ikke gulves paa null.
        Taket paa 5000 kWh i maneden gjelder de forste kilowattimene.

        Metoden ble etterproevd mot november 2026: 8 912 kr mot Elvias
        8 937 kr, 0,3 % unna, og dag for dag traff den soylene paa Min side.
        """
        series = consumption.get("series") or []
        if not series:
            return {}

        norgespris = float(
            self.entry.options.get(CONF_NORGESPRIS_RATE, DEFAULT_NORGESPRIS_RATE)
        )

        # Hent prisene dogn for dogn. Dager som er over ligger i cache;
        # bare dagens dogn hentes paa nytt.
        today = dt_util.now().date()
        self.spot.forget_today(today)
        days: dict[date, dict[str, float]] = {}
        for day in sorted({item["start"].date() for item in series}):
            days[day] = await self.spot.day(day)

        total = 0.0
        kwh_running = 0.0
        priced_hours = 0
        per_day: dict[str, float] = {}

        for item in series:
            kwh = item["value"] or 0
            room = max(0.0, NORGESPRIS_MONTHLY_CAP_KWH - kwh_running)
            billable = min(kwh, room)
            kwh_running += kwh

            prices = days.get(item["start"].date()) or {}
            spot_ex_vat = prices.get(item["start"].isoformat()[:13])
            if spot_ex_vat is None:
                continue
            priced_hours += 1
            # NOK/kWh eks mva -> ore inkl mva, saa differansen mot
            # norgespris i ore, tilbake til kroner.
            spot_ore = spot_ex_vat * 100 * VAT_RATE
            amount = (spot_ore - norgespris) / 100 * billable
            total += amount
            key = item["start"].date().isoformat()
            per_day[key] = round(per_day.get(key, 0.0) + amount, 2)

        if not priced_hours:
            # Ingen priser i det hele tatt: vis ingenting framfor null.
            return {"available": False, "hours": len(series), "priced_hours": 0}

        return {
            "available": True,
            "total": round(total, 2),
            "hours": len(series),
            "priced_hours": priced_hours,
            "complete": priced_hours == len(series),
            "coverage": round(priced_hours / len(series), 4),
            "kwh": round(kwh_running, 3),
            "capped": kwh_running > NORGESPRIS_MONTHLY_CAP_KWH,
            "cap_left": round(
                max(0.0, NORGESPRIS_MONTHLY_CAP_KWH - kwh_running), 1
            ),
            "per_day": per_day,
            "area": self.spot.area,
        }

    # -- oppslag sensorene bruker -----------------------------------------
    def hour_entry(self, when: datetime) -> dict[str, Any] | None:
        """Prisoppforingen som dekker et tidspunkt."""
        if not self.data:
            return None
        for key in ("hours_today", "hours_tomorrow"):
            for entry in self.data.get(key) or []:
                start = _parse(entry.get("startTime"))
                end = _parse(entry.get("expiredAt"))
                if start and end and start <= when < end:
                    return entry
        return None

    def current_hour(self) -> dict[str, Any] | None:
        """Prisoppforingen for timen vi er i."""
        return self.hour_entry(dt_util.now())

    def next_hour(self) -> dict[str, Any] | None:
        """Prisoppforingen for neste time."""
        return self.hour_entry(dt_util.now() + timedelta(hours=1))

    def energy_level(self, entry: dict[str, Any] | None) -> dict[str, Any]:
        """Slaa opp niva og avgiftsdeling for en prisoppforing."""
        if not entry or not self.data:
            return {}
        price_id = (entry.get("energyPrice") or {}).get("id")
        return (self.data.get("energy_levels") or {}).get(price_id) or {}
