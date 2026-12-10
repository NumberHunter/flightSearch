# easyJet fixtures

Saved responses from easyJet's unofficial website endpoints (base URL
`https://www.easyjet.com`), so parsing is tested against real data and a changed
endpoint shows up as a failing test. Prices only make sense relative to the day
they were fetched. When you re-capture a file, update its date here.

None of these endpoints needed cookies, tokens or special headers on 2026-12-06. A
plain `curl` with `User-Agent: flightsearch/0.1` got HTTP 200. About 15 requests
spaced roughly a second apart caused no throttling. On 2026-12-10 two bursts of 10
`GetLowestDailyFares` requests (back to back, then 0.15 s apart) all returned 200 with
no rate-limit headers. The homepage also answered `flightsearch/0.1` with 200 that
day. SOF→ORY returned `[]` that day, although `validRoutes` lists it until
2027-01-30: the route list and the fares can disagree.

| File | Endpoint | Fetched |
|---|---|---|
| `lowest_daily_fares_SOF_LGW.json` | `/api/routepricing/v3/searchfares/GetLowestDailyFares?departureAirport=SOF&arrivalAirport=LGW&currency=EUR` | 2026-12-06 |
| `lowest_daily_fares_LGW_SOF.json` | same, `LGW` → `SOF` | 2026-12-06 |
| `lowest_daily_fares_BOJ_MAN.json` | same, `BOJ` → `MAN` (summer-only route) | 2026-12-06 |
| `lowest_daily_fares_VAR_LGW.json` | same, `VAR` → `LGW` (route easyJet doesn't fly) | 2026-12-06 |
| `availability_SOF_LGW_return.json` | `/homepage/api/availability?origin=SOF&destination=LGW&currency=EUR&isReturn=true&startDate=2026-12-06&endDate=2027-04-25&isWorldwide=false` | 2026-12-06 |
| `availability_SOF_LGW_oneway.json` | same, `isReturn=false&startDate=2027-03-01&endDate=2027-12-31` | 2026-12-06 |
| `availability_VAR_LGW_oneway.json` | same, `VAR` → `LGW`, `isReturn=false` | 2026-12-06 |
| `homepage_routes_en.json` | **Extracted** from `/en/` (see below) | 2026-12-06 |

**Not usable:**

- **`POST /funnel/api/query`** is the real flight search. It returns every flight
  with its exact price and seats left. It's protected by Akamai Bot Manager:
  without the `_abck` cookie that Akamai's browser script sets, it returns HTTP 403
  "Access Denied" (HTML, `Server: AkamaiGHost`). Don't use it.
- **`GET /funnel/api/query/search/airports`** returns HTTP 400
  `BAD_INPUT_INVALID_COOKIES_OR_HEADERS` without a browser session.

## `GetLowestDailyFares` observations (the main endpoint)

- A JSON list with **one entry per day that has a flight, covering the route's
  whole published schedule.** There are no date parameters. SOF→LGW returned 101
  days from 2026-12-06 to 2027-04-25. BOJ→MAN returned 52 days from 2027-05-05 to
  2027-09-26. Days without flights are left out.
- Each entry has `flightNumber` (digits only, e.g. `"8592"`; the carrier is `U2`),
  `departureAirport`, `arrivalAirport`, `arrivalCountry` (ISO alpha-3),
  `departureDateTime`, `arrivalDateTime`, `outboundPrice`, `returnPrice` and
  `serviceError` (always `null` here).
- **Only the cheapest flight of each day.** On 2026-12-19, LGW→SOF has two flights
  (08:40 and 13:55), but only one appears.
- **Times are full local date-times with no UTC offset.** Departure is in the
  origin's time zone and arrival in the destination's. Arrival carries its own
  date, so overnight flights need no adjustment: BOJ→MAN on 2027-07-01 departs at
  22:05 and arrives the next day.
- **`currency` is honoured** (EUR and USD both tried). The response doesn't repeat
  the currency, so take it from the request.
- Prices are JSON numbers, usually floats (`47.49`) but sometimes ints. Use
  `Decimal(str(value))`.
- **`outboundPrice` vs `returnPrice`:** compared with the live search on
  2026-12-06 for a SOF→LGW→SOF round trip:
  - the outbound flight's price matched `outboundPrice` (47.49);
  - the return flight's price matched `returnPrice` (137.49, 224.99, 231.99), while
    `outboundPrice` was higher (151.18, 246.93, 254.49).

  Working theory: `outboundPrice` is the price as a one-way or first flight, and
  `returnPrice` is the price as the return leg of a round trip booked together.
  This is checked on only 6 flights. **Use `outboundPrice`** until it's confirmed,
  because we price each direction on its own.
- Prices are **cached by easyJet:** for the 2026-12-15 flight this endpoint said
  41.49, while the live search a few minutes later said 47.49.
- **A route easyJet doesn't fly** (VAR→LGW) or an unknown code (`SOF`→`XXX`)
  returns HTTP 200 with `[]`. It isn't an error.

## `availability` observations (fallback calendar)

- Shape: `{"startDate", "endDate", "departureFlights": [...], "returnFlights": [...]}`.
  Each entry is `{"date", "price", "lowFare"}`. With `isReturn=false`,
  `returnFlights` is `null`.
- **Any date range is accepted;** data stops where the schedule ends. A request for
  2027-03-01 to 2027-12-31 returned days only up to 2027-04-25.
- **Prices are whole numbers, rounded up** (47.49 → 48). There are no times or
  flight numbers. Days without flights are left out.
- `lowFare` is easyJet's "good deal" highlight and isn't needed.
- `GetLowestDailyFares` is better in every way. Keep this as a fallback.

## `homepage_routes_en.json` (route network)

The homepage HTML (`GET /en/`, about 240 KB compressed and 4.4 MB uncompressed)
embeds a `<script id="__NEXT_DATA__">` JSON blob. This file holds three parts of it,
with their values unchanged:

- `validRoutes` ← `props.pageProps.validRoutes`
- `airports` ← `props.pageProps.layoutData.sitecore.context.airports` (309)
- `airportGroups` ← `props.pageProps.layoutData.sitecore.context.airportGroups` (10)

To keep the file small (about 500 KB), `validRoutes` was **filtered**:

- every origin keeps only its direct routes (`isWorldwide: false`);
- **SOF keeps its full list,** connections included, so tests can check that
  connections are skipped;
- the live data has 373 origins, 3,756 direct routes and 26,364 connection entries.

**Observations:**

- `validRoutes` maps each origin code to a list of
  `{"airportCode", "startDate", "endDate", "isWorldwide", "isEasyjetWorldwide"}`.
- **`isWorldwide: true` means a connection easyJet sells** (via partners or its own
  connecting service), not a direct flight. Skip those entries.
  `isEasyjetWorldwide` doesn't indicate a direct route either: direct SOF→LGW has
  it set to `true`.
- `startDate` / `endDate` give the dates the route runs, e.g. SOF→ORY until
  2027-01-30.
- **Codes starting with `*` are easyJet's city groups** (`*LO` London, `*PA` Paris,
  `*MI` Milan, …). They appear as both origins and destinations. Our own groups
  replace them, so skip them.
- Direct routes touching Bulgaria:
  - SOF: LGW, MAN, ORY.
  - BOJ: LGW, MAN, BER, BRS.
  - VAR and PDV have none.
- `airports` entries have `code`, `name`, `country`, `countryCode` and
  `airportGroupCode`, but **no coordinates or time zones.** Those come from our
  airport reference data.
