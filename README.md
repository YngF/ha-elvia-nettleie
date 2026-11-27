# Elvia Nettleie

Home Assistant integration for [Elvia](https://www.elvia.no), the Norwegian
grid operator. Exposes the current grid tariff (*nettleie*), the capacity step
you are being billed at, your consumption, and — if you are on **Norgespris** —
a running estimate of the correction Elvia will credit you.

Norsk teknisk dokumentasjon: **[DOKUMENTASJON.md](DOKUMENTASJON.md)**. It is
the more detailed document, and it records what the live API actually does, as
opposed to what Elvia's published documentation claims.

## Why this exists

Elvia's API documentation is wrong in several places that matter, and the
existing integration appears unmaintained. Everything here was derived from
live API responses rather than from the docs:

- Elvia publishes both `GridTariffApi` and `GridTariff-Api` in its developer
  portal. **Neither is a URL.** They are product names; the real path prefix is
  `grid-tariff`.
- There are **two different credentials** with two different auth schemes. The
  metering point ID is neither of them — it is a parameter.
- The documented single call does **not** return hourly prices. It returns an
  empty `hours[]` and a null `levelId`, which is very likely why the older
  integration behaves poorly.
- The **capacity step** is not in the API at all. It is derived here, and the
  result matches the step Elvia shows on its own invoice.

## Entities

Grid tariff: current and next-hour energy rate, rate level, rate excluding
VAT, capacity step, capacity charge per month and per hour, and the margin to
the next capacity step.

Peak hours: the three peak hours of the month and their average — the figure
the capacity step is actually computed from.

Consumption: last hour, and today.

Pricing scheme (Norgespris): the adjustment against spot price, what the
state subsidy *would* have paid instead, the benefit versus spot, the time
left on the binding period, and the accumulated correction for the month.

Operational: time until the token expires, and a data-failure binary sensor.

The current-rate sensor carries the whole day's prices as attributes
(`i_dag`, `i_morgen`), so a price graph does not need a sensor per hour.

## Installation

**Search for it.** In Home Assistant 2026.11 and newer, go to
*Settings → Marketplace* and search for **Elvia Nettleie**. On older versions
the same list is in HACS. Install it, then restart Home Assistant.

**As a custom repository**, if it does not come up in search — a newly
accepted repository only appears after the catalogue's next scheduled scan.
Add `YngF/ha-elvia-nettleie` with category *Integration*, install, then
restart.

**Manually** — copy `custom_components/elvia_nettleie/` into your Home
Assistant `config/custom_components/` directory and restart.

Then: *Settings → Devices & services → Add integration → Elvia Nettleie*.

## Configuration

You need three things, all from
[developers.elvia.no](https://developers.elvia.no):

| Field | What it is |
|---|---|
| API key | A 32-character Azure APIM subscription key, sent as `X-API-Key` |
| Metering point ID | Your 18-digit *målepunkt-ID*. A parameter, not a credential |
| Token | A JWT from `elvid.elvia.io`, obtained with BankID. Only needed for meter values |

The token and the API key are **not interchangeable**, and the metering point
ID is not a key — see DOKUMENTASJON.md, which explains how the portal's own
wording invites exactly that mistake.

Options (*Configure* on the integration): pricing scheme, spot-price sensor,
Norgespris rate, and the subsidy threshold.

### The token expires, and it fails quietly

The JWT is valid for five years. When it expires, meter values stop and
nothing else breaks — so consumption silently freezes while the tariff
sensors carry on looking healthy. The `token_utloper_om` sensor exists for
this reason. **Build an alert on it**; see the suggested alerts in
DOKUMENTASJON.md.

### Spot price

The Norgespris sensors need a spot-price source. Point the integration at any
sensor that reports a price, in øre/kWh or NOK/kWh — Tibber, Nord Pool, or a
template helper. The unit is read from the entity and normalised; where no
unit is declared, a value below 20 is assumed to be NOK.

Without a spot-price sensor the tariff sensors still work. Only the
scheme-comparison sensors go unavailable, deliberately, rather than showing a
wrong number.

## Norgespris

Norgespris is a fixed **50 øre/kWh including VAT** for the first **5000 kWh
per month**, binding until 2026-12-31. It is an *alternative* to the state
electricity subsidy, not an addition, and the compensation arrives on the grid
invoice rather than the power invoice.

The monthly correction is **not exposed by any API**, so it is reconstructed
here from metered consumption and hourly spot prices. Validated against
Elvia's own published figure to within 0.3%.

Above 5000 kWh in a month the correction stops accruing and you pay full spot
price, so the cap matters. The correction sensor carries `forbruk_kwh`,
`igjen_til_taket_kwh` and `over_taket` as attributes for alerting on it.

## Limitations

- Written against a **standard private grid tariff**. Other tariff types are
  untested.
- The correction is an **estimate**. It depends on a third-party spot-price
  source and on Elvia's meter values, which lag by an hour or two.
- Tested on one metering point, in price area NO1.
- Norwegian and English translations are included; the deeper documentation is
  Norwegian only.

## Contributing

Issues and pull requests are welcome, particularly from anyone on a different
tariff type or price area. If you report a problem, the integration's
diagnostics download is the most useful thing to attach — it redacts the
credentials.

## Licence

MIT. See [LICENSE](LICENSE).

Not affiliated with or endorsed by Elvia AS.
