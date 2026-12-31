# Wizz Air fixtures

Saved responses from Wizz Air's unofficial website API, base URL
`https://be.wizzair.com/{version}/Api/` (version `29.29.0` on 2026-12-06). They
exist so parsing is tested against real data and a changed endpoint shows up as a
failing test. Prices only make sense relative to the day they were fetched. When
you re-capture a file, update its date here.

**No cookies, session, `X-RequestVerificationToken` or Kasada headers were needed**
on 2026-12-06. A plain `curl` with `User-Agent: flightsearch/0.1` and
`Content-Type: application/json` got HTTP 200, even though the website itself sends
Kasada headers (`x-kpsdk-*`) and a token with these requests. That can change at
any time. About 25 requests spaced roughly 2 seconds apart caused no throttling. The
rate limit hasn't been tested.

All timetable requests use this body, with one `flightList` entry unless noted:

```json
{"flightList":[{"departureStation":"VAR","arrivalStation":"BGY","from":"2027-02-01","to":"2027-03-14"}],
 "priceType":"regular","adultCount":1,"childCount":0,"infantCount":0}
```

| File | Endpoint and request | Fetched |
|---|---|---|
| `timetable_VAR_BGY_2027-02-01_2027-03-14.json` | `POST search/timetableV2`, VAR→BGY, 42 days | 2026-12-06 |
| `timetable_SOF_LTN_2026-12-07_2027-01-17.json` | same, SOF→LTN on its own (prices in EUR) | 2026-12-06 |
| `timetable_LTN_SOF_and_SOF_LTN_2026-12-07_2027-01-17.json` | same, two entries: LTN→SOF then SOF→LTN (both priced in GBP) | 2026-12-06 |
| `timetable_VAR_MIL_group.json` | same, VAR→`MIL` (a city code) | 2026-12-06 |
| `timetable_VAR_LGW_substitutes_LTN.json` | same, VAR→LGW (Wizz doesn't fly to LGW) | 2026-12-06 |
| `timetable_VAR_MAD_no_route.json` | same, VAR→MAD (no route) | 2026-12-06 |
| `timetable_error_range_too_long.json` | same, VAR→BGY 2027-02-01 to 2027-04-30 | 2026-12-06 |
| `smart_search_from_VAR.json` | `POST search/SmartSearchCheapFlightsV2` (body below) | 2026-12-06 |
| `map.json` | `GET asset/map?languageCode=en-gb` | 2026-12-06 |
| `homepage_nuxt_config.html` | **Extract** from `GET https://www.wizzair.com/en-gb` (see below) | 2026-12-06 |

**Not usable:** `search/search`, the booking search, is protected by Kasada
according to the `flywizz` library. It isn't needed.

## Finding the version

- **The version changes often.** An outdated one (`29.28.0`, `28.0.0`) returns
  **HTTP 404 with an HTML page**, not JSON.
- The homepage HTML (2.1 MB) has a `<script>` that sets `window.__NUXT__.config`,
  which includes `apiUrl:"https://be.wizzair.com/29.29.0/Api"`.
- `homepage_nuxt_config.html` is that one `<script>` element, unchanged except that Wizz Air's keys are `REDACTED`.
- The homepage answers non-browser clients (our `flightsearch/0.1` user agent) with
  HTTP 405, so the adapter can't read the version from it, and we don't pretend to be
  a browser.
- **Adapter behaviour (owner, 2026-12-07 and 2026-12-25):** the version is a manual setting,
  the environment variable `WIZZAIR_API_VERSION` (see `backend/.env.example`), passed in as
  `WizzAirProvider(api_version=...)`. The fallback in the code is the version last read from the
  homepage (`29.33.0` on 2026-12-25; the fixtures are from `29.29.0`).
- **Since 2026-12-31**, a 404 makes the adapter try the likely next versions (`version.py`).
  Only if none works does it raise an error saying to update the setting.
- `https://www.wizzair.com/buildnumber`, which older libraries use, now returns
  404.

## `timetableV2` observations (the main endpoint)

- Shape: `{"outboundFlights": [...], "returnFlights": [...]}`. Each `flightList`
  entry fills one list, in order. With one entry, `returnFlights` is `null`.
- **The range is at most 42 days** per entry. Asking for 2027-02-01 to 2027-04-30
  returned HTTP 400 `{"validationCodes":["InvalidTimeDateRange"]}`.
- **One entry per day with flights.** Each has `departureStation`,
  `arrivalStation`, `departureDate`, `price`, `originalPrice`, `priceType` and
  `departureDates`. Days without flights are left out.
- **`departureDates` lists every departure that day.** Each item is
  `{"date", "isCheapestOfTheDay"}`. LTN→SOF has two flights on 26 of 41 days.
  `departureDate` is always the cheapest one, and `price` belongs to it. The other
  flights have no price, so they become `PriceConfidence.CHECK` legs.
- **No arrival times and no flight numbers.** Arrivals come from
  `flightDurationMinutes` in the smart search (below).
- Times are local and have no UTC offset.
- **`priceType: "checkPrice"` has `price.amount: 0.0`. Never read that as free.**
  `originalPrice` has an amount (148.99, 287.99) whose meaning is unknown. These
  were 9 days around Christmas on LTN→SOF, so it may be a last-known price for a
  nearly full flight. Treat it as price unknown (`CHECK`).
- For `priceType: "price"`, `price` and `originalPrice` were equal in every case.
- **Currency:** prices come in the currency of the **first `flightList` entry's
  departure airport**, for every entry in the request:
  - SOF→LTN on its own: EUR (69.99).
  - The same SOF→LTN flights sent second, after LTN→SOF: GBP (60.99).

  A `currencyCode` field in the body is ignored. **Send one route per request**,
  so each price is in its departure airport's currency, then convert.
  `exchangedAmount` and `exchangedCurrencyCode` were always `null`.
- **The response can be for different airports than the request:**
  - **A city code is expanded:** VAR→`MIL` returned VAR→BGY flights.
  - **An airport Wizz doesn't serve may be swapped:** VAR→LGW returned VAR→**LTN**
    flights, presumably through the London city group.

  **Always filter by the `departureStation` / `arrivalStation` in the response.**
- **A route that doesn't exist** (VAR→MAD) returns HTTP 400
  `{"validationCodes":["InvalidMarket"]}`. Treat that as "no flights", not as a
  failure. The route map tells us which routes exist, so we shouldn't normally
  send these.

## `SmartSearchCheapFlightsV2` observations (flight durations)

Request body:

```json
{"departureStations":["VAR"],"arrivalStations":null,"stdPlan":null,"isReturnFlight":false,
 "tripDuration":"anytime","pax":1,"dateFilterType":"Flexible","departureDate":null,"returnDate":null}
```

- `{"items": [...]}`: the single cheapest upcoming flight to each destination. 20
  of VAR's 26 direct routes are here; routes without a bookable fare are missing.
- Each item has `outboundFlight.std` (local departure), `regularPrice`,
  `wdcPrice` (Wizz Discount Club), `currencyCode` and **`flightDurationMinutes`**
  (VAR→BGY 155, VAR→LTN 225).
- **Arrival time = departure + duration, calculated in UTC with both airports'
  time zones.** This assumes each route has a fixed duration, which hasn't been
  checked against real flights yet. Durations differ by direction because of
  winds: BGY→VAR was 145 on the website.
- One call per origin, cached for a long time. A route missing from the response
  gets no arrival time until it has a fare.

## `asset/map` observations (route network)

- `{"cities": [...], "javascript": ...}` with 199 entries.
- Each entry has `iata`, `shortName`, `countryCode`, `latitude` / `longitude`,
  `currencyCode` (LTN `GBP`, BUD `HUF`, SOF / VAR `EUR`), `mac` (city code: BGY →
  `MIL`, LTN → `LON`), `isFakeStation` and `connections`.
- **`isFakeStation: true` marks city groups** (`LON`, `MIL`, `PAR`, `ROM`, `STO`,
  `VEN`, `NLM`, `OOS`, `WSW`). They also appear in `connections`. Skip them; our own
  groups replace them.
- Each connection has `iata`, `operationStartDate`, `isDirectFlight` (always `true`
  here), `isConnected` (always `false`), `isDomestic` and `isNew`.
- `operationStartDate` seems to be the next flight date rather than when the route
  began. It's `1900-01-01` for some routes and next June for summer routes.
- **No time zones.** Those come from our airport reference data.
- Direct routes touching Bulgaria:
  - SOF: 41.
  - VAR: 26.
  - BOJ: 7, all summer.
  - PDV: 2 (LTN, BTS).
