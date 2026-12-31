# flightSearch
Flight search web app, similar to Skyscanner, focused on finding cheapest two-way trips to a destination, where they'd like to be there on a particular date, or for a certain number of days in a given time period where they are flexible on the exact departure and arrival dates

## Using the search page

You need [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org/). In the `backend` folder, start the API:

```
uv run flightsearch serve
```

In a second terminal, in the `frontend` folder, start the page:

```
npm install
npm run dev
```

Then open http://127.0.0.1:3000. Each search has its own address, so you can bookmark or reload it. `npm install` is only needed the first time.

A flexible search also shows a price calendar: the cheapest trip for each departure day, from green (cheap) to red (expensive). Pick a day to see its trips.

## Searching from the command line

You need [uv](https://docs.astral.sh/uv/). Docker is optional: it runs the price cache, which makes repeated searches faster.

```
cd infra
docker compose up -d
cd ../backend
uv run flightsearch search VAR,SOF LON --depart 2027-01-01:2027-01-31 --stay 3-7
```

| To search for | Use |
|---|---|
| One way | `--depart 2027-01-20` |
| Fixed dates | `--depart 2027-01-20 --return 2027-01-25` |
| Flexible dates | `--depart 2027-01-01:2027-01-31 --stay 3-7` |
| Returning within a date range, with or without `--stay` | `--depart 2027-01-01:2027-01-31 --return 2027-01-20:2027-02-10` |
| Being there for a whole day | `--be-there 2027-01-23 --stay 2-5` |
| Trips with up to 1 stop each way | add `--stops 1` |
| Shorter waits at the stop, in hours | add `--connection 2-8` |
| No waits between midnight and 05:00 | add `--no-overnight` |

Places are airport codes (`SOF`), groups (`LON`, `MIL`, `BG`) or a distance from an airport (`VAR+150km`), separated by commas. Run `uv run flightsearch search --help` for every option.

## Running the API

From the `backend` folder:

```
uv run flightsearch serve
```

Then open http://127.0.0.1:8000/docs to try it in the browser. It only accepts connections from your own computer, because it has no login.

| Address | What it does |
|---|---|
| `POST /searches` | Runs a search |
| `POST /trips/refresh` | Gets one trip's current prices; send the trip as a search returned it |
| `POST /feedback` | Saves feedback left on the page |
| `GET /places` | Lists the airports and groups you can search |
| `GET /health` | Confirms that the API is running |

## Putting it online

The app runs as three parts: the web page, the API and Redis. Only the page is public, and it answers "Not found" to anyone who hasn't opened its secret link, `https://your-address/enter/your-key`. Anyone with the link can get in, so share it carefully.

To try that setup on your own computer, run this in the `infra` folder and open http://localhost:3000/enter/local-test-key-only:

```
docker compose --profile app up --build
```

### On Railway

1. Create a project and add a **Redis** database.
2. Add this GitHub repository as a service. Name it `api`, set its root directory to `/backend`, and add these variables. Don't give it a public address.

   | Variable | Value |
   |---|---|
   | `REDIS_URL` | `${{Redis.REDIS_URL}}` |
   | `WIZZAIR_API_VERSION` | optional: where to start looking for the version; see `backend/.env.example` |

3. Add the repository again. Name it `web`, set its root directory to `/frontend`, and add these variables. Then generate a public address for it, on port 3000.

   | Variable | Value |
   |---|---|
   | `API_URL` | `http://api.railway.internal:8000` |
   | `ACCESS_KEY` | a long random text, at least 16 letters and digits |
   | `PORT` | `3000` |

4. Set all three services to the same region, and keep `api` at one replica: the limits on requests to the airlines only hold within one process.
5. Turn on **Wait for CI** for `api` and `web`, so a push is only deployed once its tests pass.

To replace the secret link, change `ACCESS_KEY`. The old link and everyone who used it stop working. When Wizz Air changes its API version, the app finds the new one itself. If it can't, Wizz Air flights are missing from searches, with a warning, until you set `WIZZAIR_API_VERSION`.

### Reading the log

On Railway, open the `api` service's logs. Each search ends with one line saying what was asked, what it found or why it found nothing, how many lookups used saved prices, and how long it took:

```
[6dmmv3] Search finished: PDV, SOF to LON, out 2027-02-07 to 2027-02-14, 3-8 nights, direct only. Result: 30 trips from 39.98 EUR. 34 lookups (18 saved, 0 failed) in 1.16 s
```

The code in brackets is the search ID, which every line about that search starts with. The page shows it when something goes wrong, so searching the log for it finds the problem. Each line is JSON with a level and fields you can filter by, such as `search_id`, `event` (`search`, `airline`, `refresh`, `feedback` or `failure`) and `no_trips_reason`. IP addresses, names and feedback text are never logged.

On your own computer the log is plain text; set `LOG_FORMAT=json` to see what Railway gets.

### Reading feedback

The "Feedback" link at the bottom of the page saves each message in Redis, under a key starting with `feedback:` and the date. On Railway, open the `Redis` service's **Data** tab to read them. They never expire, but clearing all of Redis deletes them. To clear only the saved prices, delete the keys starting with `v1:`.

[IP Geolocation by DB-IP](https://db-ip.com), used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

## Current limits

A stop means two separate tickets: if you miss the second flight, neither airline has to help. Searches with a stop only use each airline's cheapest flight of the day, so they can miss some trips. A new one can take 20 seconds or more; repeating it is much faster. They run one at a time, so another person's search can make yours wait.

If Wizz Air stays unavailable, its API version may have changed to one the app couldn't guess: see `backend/.env.example`.
