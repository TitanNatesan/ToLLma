#!/usr/bin/env python3
"""N-07 bench analysis — stdlib only (no numpy/pandas).

Reads one or more bench CSVs (header:
pass,service,endpoint,concurrency,latency_ms,http_code) and prints:

  1. per-pass table: per (pass, service, endpoint, concurrency):
     count, mean, p50, p95, p99, max, error rate
  2. aggregate table: same stats pooled across all input files/passes
     per (service, endpoint, concurrency).

Percentiles: nearest-rank (k = ceil(p*n), 1-indexed) over all parseable
samples (errors included; with err_rate 0 the sets coincide). Error rate = share of rows with http_code != "200"
(includes curl 000 timeouts and unparseable latencies).
"""
import argparse
import csv
import math
import sys
from collections import defaultdict


def pct(sorted_vals, p):
    if not sorted_vals:
        return float("nan")
    n = len(sorted_vals)
    k = max(1, min(n, math.ceil(p * n)))
    return sorted_vals[k - 1]


def stats_for(latencies, errors, total):
    lat = sorted(latencies)
    n = len(lat)
    mean = (sum(lat) / n) if n else float("nan")
    return {
        "count": total,
        "mean": mean,
        "p50": pct(lat, 0.50),
        "p95": pct(lat, 0.95),
        "p99": pct(lat, 0.99),
        "max": (lat[-1] if lat else float("nan")),
        "err": (errors / total) if total else float("nan"),
    }


def fmt(v):
    if isinstance(v, float) and math.isnan(v):
        return "n/a"
    if isinstance(v, float):
        return f"{v:.3f}"
    return str(v)


def table(rows, title):
    print(f"\n### {title}")
    print(
        "| pass | service | endpoint | conc | n | mean_ms | p50_ms | p95_ms | p99_ms | max_ms | err_rate |"
    )
    print(
        "|------|---------|----------|------|---|---------|--------|--------|--------|--------|----------|"
    )
    for r in rows:
        s = r["s"]
        print(
            f"| {r['pass']} | {r['service']} | {r['endpoint']} | {r['conc']} "
            f"| {s['count']} | {fmt(s['mean'])} | {fmt(s['p50'])} | {fmt(s['p95'])} "
            f"| {fmt(s['p99'])} | {fmt(s['max'])} | {s['err']:.4f} |"
        )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csvs", nargs="+", help="bench CSV file(s)")
    args = ap.parse_args()

    per_pass = defaultdict(lambda: {"lat": [], "err": 0, "tot": 0})
    pooled = defaultdict(lambda: {"lat": [], "err": 0, "tot": 0})

    for path in args.csvs:
        with open(path, newline="") as f:
            rd = csv.DictReader(f)
            for row in rd:
                key = (
                    row["pass"],
                    row["service"],
                    row["endpoint"],
                    row["concurrency"],
                )
                pkey = (row["service"], row["endpoint"], row["concurrency"])
                try:
                    lat = float(row["latency_ms"])
                    ok_lat = True
                except (ValueError, TypeError):
                    ok_lat = False
                    lat = None
                is_err = row["http_code"] != "200"
                per_pass[key]["tot"] += 1
                pooled[pkey]["tot"] += 1
                if is_err or not ok_lat:
                    per_pass[key]["err"] += 1
                    pooled[pkey]["err"] += 1
                if ok_lat:
                    per_pass[key]["lat"].append(lat)
                    pooled[pkey]["lat"].append(lat)

    per_rows = []
    for (p, svc, ep, conc), d in sorted(per_pass.items()):
        per_rows.append(
            {
                "pass": p,
                "service": svc,
                "endpoint": ep,
                "conc": conc,
                "s": stats_for(d["lat"], d["err"], d["tot"]),
            }
        )
    table(per_rows, "per-pass (service, endpoint, concurrency)")

    agg_rows = []
    for (svc, ep, conc), d in sorted(pooled.items()):
        agg_rows.append(
            {
                "pass": "AGG",
                "service": svc,
                "endpoint": ep,
                "conc": conc,
                "s": stats_for(d["lat"], d["err"], d["tot"]),
            }
        )
    table(agg_rows, "aggregate across all passes (pooled samples)")

    # Rust-vs-Python delta block (plain observed deltas, no superiority claim)
    print("\n### rust-minus-python deltas (aggregate means/p50/p95, ms; + = rust slower)")
    print("| endpoint | conc | d_mean_ms | d_p50_ms | d_p95_ms |")
    print("|----------|------|-----------|----------|----------|")
    agg = {}
    for r in agg_rows:
        agg[(r["service"], r["endpoint"], r["conc"])] = r["s"]
    for ep in ("/health", "/health/ready"):
        for conc in ("1", "10", "50"):
            a = agg.get(("rust", ep, conc))
            b = agg.get(("python", ep, conc))
            if a and b:
                dm = a["mean"] - b["mean"]
                d5 = a["p50"] - b["p50"]
                d9 = a["p95"] - b["p95"]
                print(
                    f"| {ep} | {conc} | {dm:+.3f} | {d5:+.3f} | {d9:+.3f} |"
                )


if __name__ == "__main__":
    sys.exit(main())
