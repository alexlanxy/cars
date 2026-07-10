#!/usr/bin/env python3
"""Generic pipeline: fetch used-car listings for any make/model, score each
car, and export ranked results.

Scoring (0-100):
  - Value (40): price vs. expected price from a least-squares fit of
    price ~ age + mileage over the fetched dataset. Cheaper than expected
    scores higher (percentile of the residual).
  - Mileage (20): percentile of miles-per-year (lower is better).
  - Title (15): clean title required for full points; salvage/rebuilt get 0.
  - Age (10): newer model years score higher.
  - Distance (10): closer to the search zip scores higher.
  - Price trend (5): recent price drop earns a bonus.

Outputs <model>_scored.csv (flat summary) and <model>_scored.json (full data).

Examples:
    python3 pipeline.py --make toyota --model prius
    python3 pipeline.py --make honda --model civic --maxprice 25000
    python3 pipeline.py --make toyota --model corolla --zip 60601 --radius 50
"""

import argparse
import csv
import json
import re
import sys
from datetime import date

from autotempest import search

CURRENT_YEAR = date.today().year

CSV_FIELDS = [
    "rank", "score", "title", "year", "trim", "price_num", "mileage_num",
    "miles_per_year", "expected_price", "value_delta", "vehicleTitle",
    "location", "distance", "dealerName", "sellerType", "price_dropped",
    "vin", "url",
]


def to_int(s):
    if s is None:
        return None
    digits = re.sub(r"[^\d]", "", str(s))
    return int(digits) if digits else None


def clean_listings(raw, min_price, max_price):
    """Parse numeric fields, drop unusable/new cars, dedupe by VIN."""
    cleaned = []
    for r in raw:
        price = to_int(r.get("price"))
        mileage = to_int(r.get("mileage"))
        year = to_int(r.get("year"))
        if not price or not mileage or not year:
            continue
        if price < min_price or price > max_price:  # junk / data errors
            continue
        if mileage < 500:  # effectively new dealer inventory, not used
            continue
        r["price_num"] = price
        r["mileage_num"] = mileage
        r["year_num"] = year
        r["age"] = max(CURRENT_YEAR - year, 0)
        r["miles_per_year"] = round(mileage / max(r["age"], 1))
        cleaned.append(r)

    # Same car often appears via multiple sources; keep the cheapest per VIN.
    by_vin = {}
    for r in cleaned:
        key = r.get("vin") or r["id"]
        if key not in by_vin or r["price_num"] < by_vin[key]["price_num"]:
            by_vin[key] = r
    return list(by_vin.values())


def fit_price_model(listings):
    """Least-squares fit price = b0 + b1*age + b2*mileage (normal equations)."""
    n = len(listings)
    sx1 = sum(r["age"] for r in listings)
    sx2 = sum(r["mileage_num"] for r in listings)
    sy = sum(r["price_num"] for r in listings)
    sx1x1 = sum(r["age"] ** 2 for r in listings)
    sx2x2 = sum(r["mileage_num"] ** 2 for r in listings)
    sx1x2 = sum(r["age"] * r["mileage_num"] for r in listings)
    sx1y = sum(r["age"] * r["price_num"] for r in listings)
    sx2y = sum(r["mileage_num"] * r["price_num"] for r in listings)

    # Solve [[n,sx1,sx2],[sx1,sx1x1,sx1x2],[sx2,sx1x2,sx2x2]] @ b = [sy,sx1y,sx2y]
    a = [[n, sx1, sx2], [sx1, sx1x1, sx1x2], [sx2, sx1x2, sx2x2]]
    v = [sy, sx1y, sx2y]
    for col in range(3):  # Gaussian elimination
        piv = max(range(col, 3), key=lambda r_: abs(a[r_][col]))
        a[col], a[piv] = a[piv], a[col]
        v[col], v[piv] = v[piv], v[col]
        for row in range(col + 1, 3):
            f = a[row][col] / a[col][col]
            for k in range(col, 3):
                a[row][k] -= f * a[col][k]
            v[row] -= f * v[col]
    b = [0.0, 0.0, 0.0]
    for row in (2, 1, 0):
        b[row] = (v[row] - sum(a[row][k] * b[k] for k in range(row + 1, 3))) / a[row][row]
    return lambda r: b[0] + b[1] * r["age"] + b[2] * r["mileage_num"]


def percentile_ranks(values, higher_is_better=True):
    """Return percentile in [0,1] for each value."""
    order = sorted(values)
    n = len(values)
    ranks = []
    for val in values:
        below = sum(1 for x in order if x < val)
        equal = sum(1 for x in order if x == val)
        pct = (below + 0.5 * equal) / n
        ranks.append(pct if higher_is_better else 1 - pct)
    return ranks


def score_listings(listings, radius):
    predict = fit_price_model(listings)
    for r in listings:
        r["expected_price"] = round(predict(r))
        r["value_delta"] = r["expected_price"] - r["price_num"]  # positive = deal

    value_pct = percentile_ranks([r["value_delta"] for r in listings])
    mpy_pct = percentile_ranks([r["miles_per_year"] for r in listings], higher_is_better=False)
    year_pct = percentile_ranks([r["year_num"] for r in listings])

    for r, vp, mp, yp in zip(listings, value_pct, mpy_pct, year_pct):
        title_status = (r.get("vehicleTitle") or "").lower()
        if title_status == "clean":
            title_score = 15.0
        elif title_status in ("", "none", "unknown"):
            title_score = 7.0
        else:  # salvage, rebuilt, lemon, flood...
            title_score = 0.0

        trend_score = 5.0 if r.get("priceRecentChange") else 0.0
        dist = float(r.get("distance") or radius)
        dist_score = max(0.0, 1 - dist / radius) * 10

        r["score_breakdown"] = {
            "value": round(vp * 40, 1),
            "mileage": round(mp * 20, 1),
            "age": round(yp * 10, 1),
            "title": title_score,
            "trend": trend_score,
            "distance": round(dist_score, 1),
        }
        r["score"] = round(sum(r["score_breakdown"].values()), 1)
        r["price_dropped"] = bool(r.get("priceRecentChange"))

    listings.sort(key=lambda r: r["score"], reverse=True)
    for i, r in enumerate(listings, 1):
        r["rank"] = i
    return listings


def run_pipeline(make, model, zip_code="60601", radius="100", pages=5,
                 min_price=2000, max_price=60000, delay=1.5, out_prefix=None):
    """Fetch, clean, score, and export. Returns the ranked listings."""
    label = f"{make.title()} {model.title()}"
    print(f"Fetching {label} listings within {radius} mi of {zip_code}...", file=sys.stderr)
    raw = search(
        [("make", make), ("model", model), ("zip", zip_code), ("radius", radius),
         ("sort", "best_match")],
        pages=pages, delay=delay,
    )
    listings = clean_listings(raw, min_price, max_price)
    print(f"{len(raw)} fetched, {len(listings)} usable after cleaning", file=sys.stderr)
    if len(listings) < 10:
        sys.exit("Not enough usable listings to score.")

    listings = score_listings(listings, float(radius))

    prefix = out_prefix or model.replace("-", "_")
    with open(f"{prefix}_scored.json", "w", encoding="utf-8") as f:
        json.dump(listings, f, indent=2)
    with open(f"{prefix}_scored.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(listings)
    print(f"Wrote {prefix}_scored.csv and {prefix}_scored.json", file=sys.stderr)
    return listings


def main():
    p = argparse.ArgumentParser(description="Fetch and score used-car listings")
    p.add_argument("--make", required=True, help="e.g. toyota, honda")
    p.add_argument("--model", required=True, help="e.g. prius, civic, corolla")
    p.add_argument("--zip", default="60601", dest="zip_code", help="search center (default 60601, Chicago Loop)")
    p.add_argument("--radius", default="100", help="search radius in miles (default 100)")
    p.add_argument("--pages", type=int, default=5, help="~100 listings per page (default 5)")
    p.add_argument("--minprice", type=int, default=2000, help="discard listings below this price")
    p.add_argument("--maxprice", type=int, default=60000, help="discard listings above this price")
    p.add_argument("--delay", type=float, default=1.5, help="seconds between page requests")
    p.add_argument("--out-prefix", help="output filename prefix (default: model name)")
    args = p.parse_args()

    listings = run_pipeline(
        args.make, args.model, zip_code=args.zip_code, radius=args.radius,
        pages=args.pages, min_price=args.minprice, max_price=args.maxprice,
        delay=args.delay, out_prefix=args.out_prefix,
    )

    print(f"\nTop 10 of {len(listings)}:")
    for r in listings[:10]:
        print(f"{r['rank']:>3}. [{r['score']:5.1f}] {r['title']} — "
              f"${r['price_num']:,} / {r['mileage_num']:,} mi / {r['location']} "
              f"({r['vehicleTitle']} title, {r['sellerType']})")


if __name__ == "__main__":
    main()
