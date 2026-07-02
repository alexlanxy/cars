# AutoTempest Fetcher

Fetches used-car listings from AutoTempest's internal search API (`/queue-results`),
the same endpoint their website uses. No dependencies — Python 3.9+ standard library only.

## Scoring pipeline

`pipeline.py` fetches listings for any make/model, cleans them (drops listings
missing price/mileage/year, near-zero-mile new inventory, and duplicate VINs),
scores each car 0-100, and writes `<model>_scored.csv` + `<model>_scored.json`:

```bash
python3 pipeline.py --make toyota --model prius
python3 pipeline.py --make honda --model civic --maxprice 25000
python3 pipeline.py --make toyota --model corolla --zip 60601 --radius 50
```

Score components: value vs. a price model fitted across the fetched dataset
(40 pts), miles per year (20), clean title (15), model year (10), distance from
the search zip (10), and a recent price drop (5). Defaults: Chicago Loop
(60601), 100-mile radius, 5 pages (~500 listings); override with `--zip`,
`--radius`, `--pages`, `--minprice`/`--maxprice`, `--out-prefix`.

## How it works

- Each request needs a `token` = SHA-256 of the decoded query string plus a salt
  constant extracted from AutoTempest's JS bundle.
- Pagination is cursor-based: each response includes a `searchAfter` array that is
  passed back to fetch the next ~100 results.
- Listings include title, year/make/model/trim, price, mileage, location, distance,
  dealer name, VIN, title status, listing URL, image URL, and price history.

## Usage

```bash
# Basic search, prints JSON to stdout
python3 autotempest.py --make honda --model civic --zip 10001 --radius 100

# Filtered search, 5 pages (~500 listings), saved to CSV
python3 autotempest.py --make toyota --model tacoma --zip 94103 --radius 200 \
    --minyear 2018 --maxprice 35000 --pages 5 --out tacomas.csv

# Save full JSON (includes price history and all fields)
python3 autotempest.py --make bmw --model 3-series --zip 60601 --pages 3 --out bmw.json
```

### Options

| Flag | Description |
|------|-------------|
| `--make`, `--model` | Vehicle make/model slugs (e.g. `honda`, `civic`) |
| `--zip`, `--radius` | Search center and radius in miles |
| `--minyear` / `--maxyear` | Model year range |
| `--minprice` / `--maxprice` | Price range in dollars |
| `--minmiles` / `--maxmiles` | Mileage range |
| `--keywords` | Free-text keyword filter |
| `--sort` | `best_match`, `priceasc`, `pricedesc`, `yeardesc`, `yearasc`, `mileageasc`, `distanceasc`, `datedesc` |
| `--pages` | Number of ~100-result pages to fetch (default 1) |
| `--delay` | Seconds between page requests (default 1.5) |
| `--out` | Output file: `.csv` for a flat summary, `.json` for full data |

## Caveats

- This uses an undocumented internal API; the salt constant and endpoint can change
  whenever AutoTempest ships a new frontend build. If you get "Invalid token provided",
  re-extract the salt from their `105.*.js` bundle (search for the `hc` export).
- Be polite: keep the default delay between pages and don't hammer the endpoint.
- Data is for personal use; check AutoTempest's terms of service before any
  commercial or large-scale use.
