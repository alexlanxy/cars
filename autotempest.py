#!/usr/bin/env python3
"""Fetch used-car listings from AutoTempest's internal search API.

AutoTempest's frontend calls https://www.autotempest.com/queue-results with the
search parameters plus a token, where token = sha256(decoded_query_string + SALT).
The salt is a constant embedded in their JS bundle. Pagination is cursor-based:
each response contains a `searchAfter` array that you pass back to get the next
page of results.

Usage examples:
    python3 autotempest.py --make honda --model civic --zip 10001 --radius 100
    python3 autotempest.py --make toyota --model tacoma --zip 94103 --radius 200 \
        --minyear 2018 --maxprice 35000 --pages 5 --out tacomas.csv
"""

import argparse
import csv
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request

BASE_URL = "https://www.autotempest.com/queue-results"
# Salt constant extracted from static.autotempest.com/prod/build/main/105.*.js
SALT = "d8007486d73c168684860aae427ea1f9d74e502b06d94609691f5f4f2704a07f"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

CSV_FIELDS = [
    "id", "title", "year", "make", "model", "trim", "price", "mileage",
    "location", "distance", "dealerName", "sellerType", "vehicleTitle",
    "vin", "sitecode", "date", "url", "img",
]


def fetch_page(params: list[tuple[str, str]]) -> dict:
    qs = urllib.parse.urlencode(params)
    token = hashlib.sha256((urllib.parse.unquote_plus(qs) + SALT).encode()).hexdigest()
    url = f"{BASE_URL}?{qs}&token={token}"
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Referer": "https://www.autotempest.com/results?" + qs,
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    # status: 0 = more results available, 1 = last page, negative = error
    if data.get("status", -1) < 0 or data.get("errors"):
        raise RuntimeError(f"API error: status={data.get('status')} errors={data.get('errors')}")
    return data


def search(base_params: list[tuple[str, str]], pages: int, delay: float) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()
    search_after = "[]"
    for page in range(1, pages + 1):
        data = fetch_page(base_params + [("searchAfter", search_after)])
        page_results = data.get("results", [])
        new = [r for r in page_results if r.get("id") not in seen]
        seen.update(r.get("id") for r in new)
        results.extend(new)
        print(f"page {page}: {len(new)} listings ({len(results)} total)", file=sys.stderr)
        if data.get("status") == 1 or not page_results or data.get("searchAfter") is None:
            break  # status 1 = last page
        search_after = json.dumps(data["searchAfter"], separators=(",", ":"))
        if page < pages:
            time.sleep(delay)
    return results


def write_output(results: list[dict], out: str | None) -> None:
    if out and out.endswith(".csv"):
        with open(out, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)
        print(f"wrote {len(results)} listings to {out}", file=sys.stderr)
    elif out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"wrote {len(results)} listings to {out}", file=sys.stderr)
    else:
        json.dump(results, sys.stdout, indent=2)
        print()


def main() -> None:
    p = argparse.ArgumentParser(description="Fetch car listings from AutoTempest")
    p.add_argument("--make", required=True, help="e.g. honda")
    p.add_argument("--model", help="e.g. civic")
    p.add_argument("--zip", required=True, dest="zip_code", help="US/CA postal code")
    p.add_argument("--radius", default="100", help="search radius in miles (default 100)")
    p.add_argument("--minyear", type=int)
    p.add_argument("--maxyear", type=int)
    p.add_argument("--minprice", type=int)
    p.add_argument("--maxprice", type=int)
    p.add_argument("--minmiles", type=int)
    p.add_argument("--maxmiles", type=int)
    p.add_argument("--keywords", help="free-text keyword filter")
    p.add_argument("--sort", default="best_match",
                   help="best_match, priceasc, pricedesc, yeardesc, yearasc, mileageasc, distanceasc, datedesc")
    p.add_argument("--pages", type=int, default=1, help="number of ~100-result pages to fetch")
    p.add_argument("--delay", type=float, default=1.5, help="seconds between page requests")
    p.add_argument("--out", help="output file (.json or .csv); prints JSON to stdout if omitted")
    args = p.parse_args()

    params = [("make", args.make), ("zip", args.zip_code), ("radius", args.radius)]
    if args.model:
        params.append(("model", args.model))
    for key in ("minyear", "maxyear", "minprice", "maxprice", "minmiles", "maxmiles", "keywords"):
        val = getattr(args, key)
        if val is not None:
            params.append((key, str(val)))
    params.append(("sort", args.sort))

    results = search(params, args.pages, args.delay)
    write_output(results, args.out)


if __name__ == "__main__":
    main()
