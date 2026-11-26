"""Konstanter for Elvia Nettleie.

Alle endepunkt og feltnavn her er verifisert mot det levende API-et
2026-11-22. Dokumentasjonen fra Elvia er utdatert eller borte, se README.md.
"""

from __future__ import annotations

from datetime import timedelta
from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "elvia_nettleie"

# --- API ------------------------------------------------------------------
# Merk: "GridTariffApi" og "GridTariff-Api" som Elvia-portalen viser er
# produktnavn, ikke URL-er. Begge gir 404. Riktig prefiks er "grid-tariff".
API_BASE = "https://elvia.azure-api.net"

# Nettleie. Krever X-API-Key (Azure APIM abonnementsnokkel, 32 tegn).
# api/1 og api/1.0 gir identisk svar; 1.0 er den dokumenterte formen.
TARIFF_BASE = f"{API_BASE}/grid-tariff/digin/api/1.0"
TARIFF_TYPES_URL = f"{TARIFF_BASE}/tarifftype"
TARIFF_QUERY_URL = f"{TARIFF_BASE}/tariffquery"
TARIFF_MP_URL = f"{TARIFF_BASE}/tariffquery/meteringpointsgridtariffs"

# Malerverdier. Krever Authorization: Bearer <JWT>. Nokkelen over virker ikke.
# Versjon er per operasjon: metervalues er v1, maxhours er v2.
METERVALUES_URL = f"{API_BASE}/customer/metervalues/api/v1/metervalues"
MAXHOURS_URL = f"{API_BASE}/customer/metervalues/api/v2/maxhours"

# Ingen rate-limit-headere finnes pa noen av endepunktene, og ingenting er
# dokumentert. Prisene er publisert per time og tariffstrukturen endres et
# par ganger i aret, saa en time er rikelig.
UPDATE_INTERVAL = timedelta(hours=1)
REQUEST_TIMEOUT = 30

# --- Konfigurasjon --------------------------------------------------------
CONF_API_KEY = "api_key"
CONF_METERING_POINT_ID = "metering_point_id"
CONF_TOKEN = "token"
CONF_PRICE_ENTITY = "price_entity"
CONF_SCHEME = "scheme"
CONF_NORGESPRIS_RATE = "norgespris_rate"
CONF_SUPPORT_THRESHOLD = "support_threshold"
CONF_PRICE_AREA = "price_area"

PRICE_AREAS = ["NO1", "NO2", "NO3", "NO4", "NO5"]
DEFAULT_PRICE_AREA = "NO1"

SCHEME_NORGESPRIS = "norgespris"
SCHEME_SPOT = "spot"
SCHEMES = [SCHEME_NORGESPRIS, SCHEME_SPOT]

# --- Standardverdier for stotteordningene ---------------------------------
# Norgespris: fast 50 ore/kWh inkl. mva. Bindingstid til 31.12.2026.
DEFAULT_NORGESPRIS_RATE = 50.0
NORGESPRIS_BINDING_END = "2026-12-31"
NORGESPRIS_MONTHLY_CAP_KWH = 5000

# Stromstotte: terskel 77 ore/kWh eks. mva fra 01.01.2026 (var 75 i 2025).
# For 2027 er 79 ore foreslatt, ikke vedtatt, derfor konfigurerbar.
DEFAULT_SUPPORT_THRESHOLD = 77.0
SUPPORT_COVERAGE = 0.90
VAT_RATE = 1.25

# Spotpris per time, for aa regne ut Norgespris-korreksjonen. Elvia har
# ingen slik tjeneste: 59 operasjonsstier ble provd, bare tre finnes
# (metervalues v1, maxhours v1 og v2). Korreksjonen regnes ut i Elvias
# fakturasystem og vises bare paa Min side.
#
# hvakosterstrommen.no gir timespriser gratis og uten noekkel, men svarer
# 403 paa urllib sin standard User-Agent, saa den maa settes. Prisene er
# eks. mva. De ber om at svarene caches; derfor hentes en dag bare en gang.
SPOT_PRICE_URL = "https://www.hvakosterstrommen.no/api/v1/prices/{year}/{month:02d}-{day:02d}_{area}.json"
SPOT_USER_AGENT = "home-assistant-elvia-nettleie/1.0"

# Varsle i god tid for JWT-en ryker. Den har fem ars levetid og fornyes
# bare med manuell BankID-innlogging, saa dette ma sees lenge i forveien.
TOKEN_WARN_DAYS = 90
