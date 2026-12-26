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

Then open http://127.0.0.1:8000/docs to try it in the browser. It only accepts connections from your own computer, because it has no login yet.

| Address | What it does |
|---|---|
| `POST /searches` | Runs a search |
| `POST /trips/refresh` | Gets one trip's current prices; send the trip as a search returned it |
| `GET /places` | Lists the airports and groups you can search |
| `GET /health` | Confirms that the API is running |

## Current limits

A stop means two separate tickets: if you miss the second flight, neither airline has to help. Searches with a stop try at most 20 connection airports and only each airline's cheapest flight of the day, so they can miss some trips. A new one can take 20 seconds or more; repeating it is much faster.

If Wizz Air stops working, its API version has probably changed: see `backend/.env.example`.
