# flightSearch
Flight search web app, similar to Skyscanner, focused on finding cheapest two-way trips to a destination, where they'd like to be there on a particular date, or for a certain number of days in a given time period where they are flexible on the exact departure and arrival dates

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

Places are airport codes (`SOF`), groups (`LON`, `MIL`, `BG`) or a distance from an airport (`VAR+150km`), separated by commas. Run `uv run flightsearch search --help` for every option.

Only direct flights are searched for now. If Wizz Air stops working, its API version has probably changed: see `backend/.env.example`.
