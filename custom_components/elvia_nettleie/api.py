"""Klient mot Elvias to API-er.

Nettleie-API-et og malerverdi-API-et bruker to helt ulike autentiseringer og
er ikke utbyttbare:

* Nettleie  -> X-API-Key: <Azure APIM abonnementsnokkel>
* Malerverdi -> Authorization: Bearer <JWT fra elvid.elvia.io>

Malepunkt-ID-en er aldri en nokkel. Sendes den som X-API-Key svarer
portalen 401 "invalid subscription key".
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
from datetime import date, datetime, timezone
from typing import Any

import aiohttp

from .const import (
    LOGGER,
    MAXHOURS_URL,
    METERVALUES_URL,
    REQUEST_TIMEOUT,
    SPOT_PRICE_URL,
    SPOT_USER_AGENT,
    TARIFF_MP_URL,
    TARIFF_QUERY_URL,
)


class ElviaError(Exception):
    """Generell feil mot Elvia."""


class ElviaAuthError(ElviaError):
    """Avvist autentisering. Nokkel eller token ma fornyes."""


def token_expiry(token: str) -> datetime | None:
    """Les exp-kravet ut av JWT-en uten a verifisere signaturen.

    Vi validerer ikke token, vi vil bare vite nar den doer. Returnerer None
    hvis token ikke er en lesbar JWT.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = parts[1]
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        exp = json.loads(raw).get("exp")
    except (ValueError, binascii.Error, json.JSONDecodeError):
        return None
    if not isinstance(exp, (int, float)):
        return None
    return datetime.fromtimestamp(exp, timezone.utc)


class ElviaClient:
    """Henter nettleie og malerverdier."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        metering_point_id: str,
        token: str,
    ) -> None:
        """Ta vare pa sesjon og legitimasjon."""
        self._session = session
        self._api_key = api_key
        self._mpid = metering_point_id
        self._token = token

    # -- lavniva ----------------------------------------------------------
    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Utfor et kall og gi tilbake avkodet JSON."""
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                response = await self._session.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                )
                text = await response.text()

                if response.status in (401, 403):
                    # Ikke logg kroppen; den kan gjenta nokkelen.
                    raise ElviaAuthError(
                        f"{response.status} fra {url.rsplit('/', 1)[-1]}: "
                        "nokkel eller token ble avvist"
                    )
                if response.status == 204 or not text.strip():
                    return None
                if response.status != 200:
                    raise ElviaError(
                        f"HTTP {response.status} fra {url}: {text[:200]}"
                    )
                return json.loads(text)
        except TimeoutError as err:
            raise ElviaError(f"Tidsavbrudd mot {url}") from err
        except aiohttp.ClientError as err:
            raise ElviaError(f"Nettverksfeil mot {url}: {err}") from err
        except json.JSONDecodeError as err:
            raise ElviaError(f"Ugyldig JSON fra {url}") from err

    def _tariff_headers(self) -> dict[str, str]:
        """Headere for nettleie-API-et."""
        return {"X-API-Key": self._api_key, "Cache-Control": "no-cache"}

    def _meter_headers(self) -> dict[str, str]:
        """Headere for malerverdi-API-et."""
        return {
            "Authorization": f"Bearer {self._token}",
            "Cache-Control": "no-cache",
        }

    # -- nettleie ---------------------------------------------------------
    async def metering_point_tariff(self) -> dict[str, Any]:
        """Hvilken tariff malepunktet faktisk staar paa.

        Dette er det eneste kallet som vet det. Svarets hours[] er alltid
        tomt, saa prisene per time maa hentes med tariff_hours().
        """
        data = await self._request(
            "POST",
            TARIFF_MP_URL,
            headers=self._tariff_headers(),
            json_body={"range": "today", "meteringPointIds": [self._mpid]},
        )
        collections = (data or {}).get("gridTariffCollections") or []
        if not collections:
            raise ElviaError(
                "Ingen gridTariffCollections i svaret; er malepunkt-ID-en riktig?"
            )
        return collections[0]

    async def tariff_hours(self, tariff_key: str, day_range: str) -> dict[str, Any]:
        """Priser time for time for en tariff.

        day_range er yesterday, today eller tomorrow. Svaret er selvstendig:
        hours[].energyPrice.id peker inn i priceInfo.energyPrices[] i samme
        svar, saa niva og avgiftsdeling kan slaas opp derfra.
        """
        data = await self._request(
            "GET",
            TARIFF_QUERY_URL,
            headers=self._tariff_headers(),
            params={"TariffKey": tariff_key, "Range": day_range},
        )
        if not data or "gridTariff" not in data:
            raise ElviaError(f"Tomt svar for Range={day_range}")
        return data["gridTariff"]

    # -- malerverdier -----------------------------------------------------
    async def meter_values(
        self, start: datetime | None = None, end: datetime | None = None
    ) -> dict[str, Any] | None:
        """Timesforbruk. Token-et er bundet til malepunktet, saa ingen
        parametre er nodvendige.

        Uten tidsrom gir API-et inneverende dogn. Med startTime/endTime gir
        det hele perioden - verifisert mot november 2026, der summen traff
        Elvias egen forbrukstall paa kWh-en.
        """
        params: dict[str, str] = {}
        if start is not None:
            params["startTime"] = start.isoformat()
        if end is not None:
            params["endTime"] = end.isoformat()
        data = await self._request(
            "GET",
            METERVALUES_URL,
            headers=self._meter_headers(),
            params=params or None,
        )
        points = (data or {}).get("meteringpoints") or []
        return points[0] if points else None

    async def max_hours(self) -> dict[str, Any] | None:
        """De tre maksimaltimene som bestemmer kapasitetstrinnet."""
        data = await self._request(
            "GET", MAXHOURS_URL, headers=self._meter_headers()
        )
        points = (data or {}).get("meteringpoints") or []
        return points[0] if points else None

    async def verify(self) -> str:
        """Sjekk at begge legitimasjonene virker. Gir tariffKey tilbake."""
        collection = await self.metering_point_tariff()
        tariff_key = (
            collection.get("gridTariff", {}).get("tariffType", {}).get("tariffKey")
        )
        if not tariff_key:
            raise ElviaError("Fant ingen tariffKey for malepunktet")
        # Malerverdi-API-et har egen autentisering og maa sjekkes for seg.
        await self.max_hours()
        LOGGER.debug("Legitimasjon verifisert, tariffKey=%s", tariff_key)
        return tariff_key


class SpotPriceClient:
    """Timespriser fra hvakosterstrommen.no.

    Elvia oppgir ingen spotpris og ingen korreksjon, saa den maa hentes
    utenfra for aa kunne regne ut hva Norgespris gir tilbake.

    Prisene er **eks. mva** og i NOK/kWh. En dag som er over endrer seg
    aldri, saa den caches for godt; inneverende dogn hentes paa nytt.
    """

    def __init__(self, session: aiohttp.ClientSession, area: str) -> None:
        """Ta vare pa sesjon og prisomrade."""
        self._session = session
        self._area = area
        self._cache: dict[date, dict[str, float]] = {}

    @property
    def area(self) -> str:
        """Prisomradet som brukes."""
        return self._area

    def forget_today(self, today: date) -> None:
        """Glem dagens priser, slik at de hentes paa nytt."""
        self._cache.pop(today, None)

    async def day(self, day: date) -> dict[str, float]:
        """Priser for et dogn, som {ISO-time-prefiks: NOK/kWh eks mva}.

        Returnerer tom dict hvis dagen ikke kan hentes. Det er ikke en feil
        som skal velte resten av integrasjonen - nettleien virker uten
        spotpris - men det gjor korreksjonen ufullstendig, og det maa vises.
        """
        if day in self._cache:
            return self._cache[day]

        url = SPOT_PRICE_URL.format(
            year=day.year, month=day.month, day=day.day, area=self._area
        )
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                response = await self._session.get(
                    url, headers={"User-Agent": SPOT_USER_AGENT}
                )
                if response.status != 200:
                    # 403 betyr som regel at User-Agent mangler.
                    LOGGER.debug("Spotpris %s ga HTTP %s", day, response.status)
                    return {}
                rows = await response.json(content_type=None)
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            LOGGER.debug("Spotpris %s feilet: %s", day, err)
            return {}

        prices = {
            row["time_start"][:13]: row["NOK_per_kWh"]
            for row in rows or []
            if "time_start" in row and "NOK_per_kWh" in row
        }
        if prices:
            self._cache[day] = prices
        return prices
