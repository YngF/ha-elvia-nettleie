# Elvia Nettleie — teknisk dokumentasjon

Dette er notatene bak integrasjonen: hvilket API som faktisk svarer, hva hver
legitimasjon egentlig er, og hvorfor enkelte tall regnes ut her i stedet for å
hentes. **Alt er lest av det levende API-et, ikke av dokumentasjonen**, som er
utdatert eller borte — se «Dokumentasjonen duger ikke» nedenfor.

Oppsett og entitetsoversikt står i [README.md](README.md). Dette dokumentet er
for den som vil vite *hvorfor*, eller som skal vedlikeholde koden.

---

## Hvilket API er det riktige

Elvia-portalen viser både `GridTariffApi` og `GridTariff-Api`, og
dokumentasjonen er uenig med seg selv om hvilket som gjelder.

**Begge er feil.** Begge gir `404`. De er *produktnavn* i Azure-portalen, ikke
deler av en URL. Riktig prefiks er `grid-tariff`, med liten forbokstav og
bindestrek:

| Prøvd sti på `https://elvia.azure-api.net` | Svar |
|---|---|
| `GridTariffApi/digin/api/1/tarifftype` | 404 |
| `GridTariff-Api/digin/api/1/tarifftype` | 404 |
| `grid-tariff/digin/api/1.0/tarifftype` | 200 |

`v=1.0` som spørringsparameter er **ikke** nødvendig. `api/1` og `api/1.0`
gir identisk svar, så den gamle integrasjonens `api/1` var aldri feil. Vi
bruker `api/1.0` fordi det er den formen Elvias egen Postman-samling
dokumenterer.

For målerverdier er versjonen **per operasjon**, ikke per API:
`metervalues` ligger på `v1` (`v2` gir 404), `maxhours` på `v2`.

## Hva legitimasjonen faktisk er

Tre forskjellige ting, og de er ikke utbyttbare:

| Verdi | Hva det er | Hvor den brukes |
|---|---|---|
| `api_key`, 32 tegn | Azure APIM **abonnementsnøkkel** | `X-API-Key`-header på nettleie-API-et |
| `metering_point_id`, 18 siffer | Målepunkt-ID (målepunkt-Id) | **Parameter** i forespørselen. Aldri en nøkkel. |
| `token`, JWT | Bearer-token fra `elvid.elvia.io` | `Authorization`-header på målerverdi-API-et |

**Målepunkt-ID-en er ikke en abonnementsnøkkel.** Sendes den som `X-API-Key`
svarer porten `401 "Access denied due to invalid subscription key"`. Dette er
verifisert, ikke antatt. Porten sier selv hva den vil ha:

```
WWW-Authenticate: AzureApiManagementKey
    realm="https://elvia.azure-api.net/grid-tariff", name="X-API-Key", type="header"
```

mens målerverdi-API-et svarer `{"statusCode": 401, "message": "JWT not present."}`.
Abonnementsnøkkelen virker **ikke** der, og token-et virker ikke på nettleien.

`Ocp-Apim-Subscription-Key` virker også på nettleie-API-et, men `X-API-Key` er
det porten selv annonserer, så det er det vi bruker.

### Token-et utløper — og det er en stille feil med dato

JWT-en er RS256 fra `https://elvid.elvia.io`, utstedt via BankID med
**fem års levetid**:

```
iat   2024-01-31
exp   2029-01-29
scope kunde.access-information.delegated-useraccess,
      kunde.delegated-useraccess,
      kunde.metervalues.delegated-useraccess
```

Det finnes **ingen refresh-token og ingen token-endepunkt**. Fornyelse er
manuell BankID-innlogging hos Elvia. Den 29. januar 2029 dør alle
målerverdi-sensorene uten forvarsel om ingen ser etter.

Derfor finnes `sensor.*_token_utloper_om`, som teller dager og setter
attributtet `maa_fornyes_snart` når det er under 90 dager igjen. **Lag et
varsel på den.** Spør alltid hva stille svikt ser ut som, og legg alarmen inn
samtidig som sensoren — en måler som slutter å måle ser ut som en måler som
måler null.

## Endepunktene som brukes

| Metode | Sti | Auth | Hva |
|---|---|---|---|
| POST | `/grid-tariff/digin/api/1.0/tariffquery/meteringpointsgridtariffs` | `X-API-Key` | Hvilken tariff målepunktet står på |
| GET | `/grid-tariff/digin/api/1.0/tariffquery?TariffKey=…&Range=today\|tomorrow` | `X-API-Key` | Priser time for time |
| GET | `/customer/metervalues/api/v1/metervalues` | Bearer | Timesforbruk |
| GET | `/customer/metervalues/api/v2/maxhours` | Bearer | De tre maksimaltimene |

### Fella: POST-en gir ikke timesprisene

Dette er sannsynligvis grunnen til at den gamle integrasjonen fungerer dårlig.

`POST …/meteringpointsgridtariffs` gir prisstrukturen og — det eneste stedet
dette finnes — **hvilken tariff målepunktet faktisk har**. Men:

* `tariffPrice.hours` er **tom**. Null oppføringer.
* `meteringPointsAndPriceLevels[0].currentFixedPriceLevel.levelId` er **null**.
  API-et sier altså *ikke* hvilket kapasitetstrinn du ligger på.

`GET …/tariffquery?TariffKey=…&Range=…` er det som fyller `hours[]`, med 24
oppføringer per døgn. `Range=tomorrow` virker, så morgendagens priser er
tilgjengelige. Svaret er selvstendig: `hours[].energyPrice.id` peker inn i
`priceInfo.energyPrices[]` i *samme* svar, så nivå (`CHEAP`/`EXPENSIVE`),
sesong og avgiftsdeling slås opp derfra.

Begge kallene er altså nødvendige. POST-en for å vite hvilken tariff, GET-en
for å vite prisene.

### Helg og helligdag er allerede håndtert av Elvia

Tariffen har `useWeekendPrices: true` og `usePublicHolidayPrices: true`, og
`hours[]` reflekterer det ferdig. Verifisert: søndag 2026-11-22 ga `0.314`
flatt alle 24 timer, mandag 2026-11-23 ga `0.314` kl. 00–06 og 22–24 og
`0.464` kl. 06–22. **Ikke bygg døgn- og helgekalenderen på nytt**, les
`hours[]`.

## Hva integrasjonen regner ut selv

To ting finnes ikke i API-et og må regnes ut:

**1. Kapasitetstrinnet.** `levelId` er null, så trinnet finnes ved å matche
snittet av månedens tre maksimaltimer (fra `maxhours`) mot `priceLevels[]`.
For dette målepunktet: snitt 14,37 kWh/h → trinnet 10–15 kWh/h → 585 kr/mnd.

To feller her, begge håndtert:

* **Øverste trinn har `valueMax: null`** (over 100 kWh/h). Kode som ikke tar
  høyde for `None` krasjer den måneden forbruket går over.
* **`maxHoursAggregate` har ett element per måned bakover**, skilt med
  `noOfMonthsBack`. Vi plukker eksplisitt `0`, ikke `aggregates[0]`. Snur
  Elvia rekkefølgen ville posisjon gitt forrige måneds snitt, og dermed feil
  kapasitetstrinn, helt stille.

**2. Strømstøtte og Norgespris.** Ingen av Elvias API-er nevner strømstøtte,
strømstønad eller Norgespris i det hele tatt. Det må regnes fra spotprisen,
som Elvia ikke oppgir.

## Norgespris, ikke strømstøtte

Dette anlegget står på **Norgespris**, som er et *alternativ* til
strømstøtten, ikke et tillegg. Elvia: «Norgespris er et alternativ til
strømstøtten og må aktivt bestilles.» Derfor er det ingen
strømstøtte-sensor som later som den utbetaler noe.

Mekanikken: du betaler markedspris til strømleverandøren, og **nettselskapet
justerer nettleiefakturaen** opp eller ned slik at du ender på den faste
prisen. Kompensasjonen kommer altså via nettleien, ikke via strømregningen.

* Fast pris **50 øre/kWh inkl. mva** (40 øre eks. mva).
* Tak **5000 kWh per måned** for husholdning.
* **Bindingstid til 31.12.2026.** Ingen ordning er vedtatt etter det.

Sensorene:

| Sensor | Regnestykke |
|---|---|
| `norgespris_justering` | `spot_inkl_mva − 50`. Positiv = penger tilbake på nettleien. |
| `stromstotte_alternativ` | `max(0, spot_eks_mva − terskel) × 0,90 × 1,25`. Sammenligningsgrunnlag, **ikke** støtte du får. |
| `norgespris_fordel` | `(spot − støtte) − 50`. Positiv = Norgespris er billigst. |
| `norgespris_bindingstid` | Dager til 31.12.2026. |

Terskelen er **77 øre/kWh eks. mva** fra 01.01.2026 (75 i 2025, 73 i 2024),
staten dekker 90 %, regnet time for time. For 2027 er 79 øre *foreslått*, ikke
vedtatt — derfor er terskelen en innstilling og ikke en konstant.
Merk at Elvias egen side fortsatt oppgir 93,75 øre inkl. mva, som er 2025-tallet.

### Korreksjonen finnes ikke i API-et, og regnes ut her

Tallet «Korreksjon» på Elvias Min side — det du får igjen fordi du står på
Norgespris — **finnes ingen steder i API-et.** 59 operasjonsstier ble prøvd
mot begge API-ene; bare tre svarer (`metervalues` v1, `maxhours` v1 og v2).
Ingen kostnads-, korreksjons- eller avregningstjeneste eksisterer. Elvia
regner det ut i fakturasystemet og viser det bare i nettleseren.

`norgespris_korreksjon` anslår det i stedet, time for time:

    (spotpris inkl. mva − norgespris) × kWh

summert fra den 1. i måneden. Differansen **gulves ikke på null**: er
spotprisen lavere enn norgespris, legger nettselskapet til i stedet for å
trekke fra, og da skal tallet være negativt. Taket på **5000 kWh i måneden**
gjelder de første kilowattimene; forbruk over det gir ingen korreksjon.

To datakilder, og begge er nødvendige fordi Elvia bare gir den ene:

* **Forbruk per time** fra `metervalues` med `startTime`/`endTime`. At
  intervallet virker er verifisert: november 2026 ga 523 timer og
  4416,107 kWh, som er nøyaktig Elvias eget forbrukstall. Hele måneden
  hentes i ett kall, og dagens tall filtreres ut av det samme svaret, så
  dette koster ikke et ekstra API-kall.
* **Spotpris per time** fra `hvakosterstrommen.no`, gratis og uten nøkkel.
  Prisene er eks. mva i NOK/kWh. **Tjenesten svarer 403 på urllib sin
  standard User-Agent**, så den må settes — det er ikke en feil i koden.
  Et døgn som er over endrer seg aldri og caches derfor for godt; bare
  inneværende døgn hentes på nytt. Første innhenting etter omstart henter
  én fil per døgn så langt i måneden, deretter er det ett kall i timen.

**Etterprøvd mot virkeligheten:** for november 2026 ga utregningen
**8 912 kr** mot Elvias **8 937 kr**, altså 0,3 % unna, og dag for dag traff
den søylene på Min side (11. november høyest med 639 kr, 15. lavest med
292 kr). Avviket er trolig avrunding og at de siste timene ikke er avregnet.

Merk at dette er et **anslag**, ikke en faktura. Det bruker ren områdespris,
som er det ordningen faktisk regnes av — i motsetning til de tre andre
ordnings-sensorene, som leser en Tibber-sensor med påslag i seg og derfor er
grovere. Prisområdet er en innstilling; `NO1` er standard.

Går spotpris-tjenesten ned, blir sensoren `unavailable` framfor å vise et
for lavt tall. Mangler bare noen timer, vises anslaget med `fullstendig:
false` og `dekning` under 1,0. **Resten av integrasjonen er upåvirket** —
nettleien kommer fra Elvia og trenger ingen spotpris.

### Viktig forbehold om spotpriskilden

Sensorene leser spotprisen fra en entitet du velger, med
`sensor.strompris_i_ore_kwh` (Tibber × 100) som det naturlige valget her.

**Tibbers pris inkluderer Tibbers påslag og månedsavgift.** Ordningene regnes
av den rene områdsprisen. Tallene er derfor *omtrentlige* — gode nok til å
vurdere om bindingen bør fornyes, ikke til å ettergå en faktura. Peker du
senere på en ren spotpris-sensor blir de riktige; enheten leses av
`unit_of_measurement`, så både øre/kWh og kr/kWh virker.

## Oppdateringsfrekvens og grenser

**Ingen rate-limit-headere finnes på noe endepunkt** —
ikke `x-ratelimit-*`, ikke `retry-after`, ikke `cache-control`. Ingenting er
dokumentert heller. Grensene er altså *ukjente*, ikke fraværende.

Integrasjonen henter **en gang i timen** (fem kall per runde, 120 kall per
døgn). Det er rikelig: prisene publiseres per time, og `tariffType.lastUpdated`
viser at selve strukturen endres et par ganger i året. Prissensorene skriver
tilstanden på nytt fem sekunder etter hvert timeskifte *uten* å spørre API-et,
slik at «nå»-verdien er riktig selv om hentingen ikke traff timeskiftet.

Ikke sett intervallet lavere uten grunn. Grensene er ukjente, og Elvia har
ingen interesse i å fortelle oss hvor de går.

## Dokumentasjonen duger ikke

Alt over er lest av API-et fordi dokumentasjonen ikke finnes lenger:

* `developers.elvia.no/api-details` og `/apis` — svarer 200, men innholdet er
  et tomt Azure-portalskall på ~240 tegn. JavaScript-app, ingenting å lese.
* `docs.elvia.io` — DNS svarer ikke. Borte.
* `github.com/3lvia/grid-tariff-api` — **arkivert og låst siden 2023-09-25.**
  Postman-samlingen der er den eneste konkrete kilden, og dens skjemaer er
  uoppløste plassholdertekster («reference … schema.json not found»). **Ingen
  dokumentasjon bekrefter et enkelt feltnavn.**

Når noe skal endres her: spør API-et, ikke dokumentasjonen. Et par linjer
`curl` mot et endepunkt avgjør et spørsmål som portalen ikke kan svare på.


## Entitets-ID-er og omdøping

**En ny sensor arver områdenavnet.** HA bygger entitets-ID-en som
`<område> <enhet> <entitet>`, så legger du til en sensor i koden, dukker den
opp som `sensor.<ditt_område>_elvia_nettleie_<noe>` og ikke som en søsken av
de andre. Det må ryddes for hånd. Det er også forklaringen hvis ID-ene dine
ser ulike ut.

**Døp om i grensesnittet, ikke i `.storage/core.entity_registry`.** HA holder
registeret i minne og skriver sin egen kopi — blant annet ved avslutning — så
en filredigering overlever bare hvis HA tilfeldigvis ikke lagrer i mellomtiden.
Det er flaks, ikke metode. Her ble det etterprøvd: 20 entiteter overlevde en
filredigering, mens den 21. ble skrevet tilbake til det gamle navnet ved neste
omstart. Grensesnittet flytter dessuten langtidsstatistikken med over, noe en
filredigering ikke gjør.

**Ikke sett `device_class: MONETARY` på kronebeløp.** Den krever en ISO
4217-kode som `NOK`; med `kr` avviser HA entiteten *stille* — den blir borte
uten feilmelding, uten krasjdump, og de øvrige entitetene kommer opp som
normalt. Alle kronebeløp her oppgis derfor uten `device_class`.

**Tre attributtnavn er et offentlig grensesnitt.** `forbruk_kwh`,
`igjen_til_taket_kwh` og `over_taket` på korreksjonssensoren leses av
dashbordkort og varsler. Et dashbordkort som står på `attribute:` blir blankt
uten feilmelding hvis navnet endres, og ingen søk i HA finner referansen.
Behandle dem som låst.

## Varsler det er verdt å lage

Sensorer alene varsler ingenting. Disse fem dekker svikt som ellers er stille:

| Varsel | Utløser |
|---|---|
| Henter ikke data | `datafeil`-binærsensoren på i 2 timer |
| Token må fornyes | ukentlig, når `token_utloper_om` < 90 dager |
| Nær neste kapasitetstrinn | `kapasitetsledd_margin` < 0,5 kWh/h i 30 min |
| Bindingstid løper ut | ukentlig, når `norgespris_bindingstid` < 30 dager |
| Nærmer seg 5000 kWh-taket | under 3 døgns margin, og igjen når taket nås |

To mønstre, med vilje: øyeblikkelig varsling for det som må gjøres noe med nå,
og ukentlig påminnelse for frister. En engangsvarsling på en frist er
bortkastet hvis den treffer en reise.

**Taket måles i døgn, ikke i kilowattimer.** 500 kWh igjen er noen få døgn i
november og flere uker i juli, så en fast kWh-grense er ubrukelig halve året.
Regn heller ut hvor lenge marginen holder ved månedens eget snittforbruk
(`igjen_til_taket_kwh / (forbruk_kwh / now().day)`) og varsle under tre døgn.
Legg på en ekstra utløser på at `over_taket` blir sann: det øyeblikket endrer
i seg selv hva strømmen koster, fra 50 øre til full spotpris.

De øyeblikkelige bør bruke `numeric_state`/`state`, som bare utløser når
verdien *krysser* grensen. Er den allerede under ved en omstart, varsles det
ikke på nytt — en avveining mot å bli maset på hver time.
