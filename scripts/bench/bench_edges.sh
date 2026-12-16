#!/usr/bin/env bash
# N-07 reproducible local benchmark harness (loopback only, read-only).
# GET-only against 127.0.0.1 :8101 / :8000 /health + /health/ready
# (Rust gateway :8101 vs Python platform-workspace :8000).
# NO POST, NO spend, NO ledger writes. 5s timeout per request.
#
# Usage:
#   scripts/bench/bench_edges.sh [OUT_CSV] [PASS_LABEL]
# Defaults:
#   OUT_CSV  = scripts/bench/results_<utc-timestamp>_<pass>.csv
#   PASS_LABEL = basename of OUT_CSV without extension
#
# Method:
#   warm-up 50 GETs per endpoint (discarded), then for concurrency in
#   {1,10,50} x 200 requests per endpoint. Concurrency is implemented as
#   N background workers, each running its share SEQUENTIALLY (curl loop),
#   synchronized with `wait`. Each worker logs to its own tmp file to avoid
#   interleaved writes; results are appended to the CSV afterwards.
set -euo pipefail

OUT_CSV="${1:-}"
PASS_LABEL="${2:-}"

if [ -z "$OUT_CSV" ]; then
  TS="$(date -u +%Y%m%dT%H%M%SZ)"
  OUT_CSV="scripts/bench/results_${TS}_pass1.csv"
fi
if [ -z "$PASS_LABEL" ]; then
  PASS_LABEL="$(basename "$OUT_CSV" .csv)"
fi

mkdir -p "$(dirname "$OUT_CSV")"
TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT

echo "pass,service,endpoint,concurrency,latency_ms,http_code" > "$OUT_CSV"

# service | endpoint-path | url
ENDPOINTS=(
  "python|/health|http://127.0.0.1:8000/health"
  "python|/health/ready|http://127.0.0.1:8000/health/ready"
  "rust|/health|http://127.0.0.1:8101/health"
  "rust|/health/ready|http://127.0.0.1:8101/health/ready"
)
CONCURRENCIES=(1 10 50)
REQS_PER_CELL=200
WARMUP=50

worker_run() {
  # $1=url $2=tmpfile $3=count
  local url="$1" tmp="$2" n="$3"
  local i out code t ms
  : > "$tmp"
  for ((i=0; i<n; i++)); do
    out="$(curl -s -o /dev/null -m 5 -w "%{http_code} %{time_total}" "$url" 2>/dev/null || echo "000 5.000")"
    code="$(echo "$out" | awk '{print $1}')"
    t="$(echo "$out" | awk '{print $2}')"
    case "$t" in
      ''|*[!0-9.]* ) t="5.000" ;;
    esac
    case "$code" in
      ''|*[!0-9]* ) code="000" ;;
    esac
    ms="$(awk -v t="$t" 'BEGIN { printf "%.3f", t * 1000 }')"
    echo "${ms},${code}" >> "$tmp"
  done
}

echo "== N-07 bench pass=${PASS_LABEL} out=${OUT_CSV} ==" >&2
echo "warm-up: ${WARMUP} GETs per endpoint (discarded)" >&2
for spec in "${ENDPOINTS[@]}"; do
  url="${spec##*|}"
  for ((i=0; i<WARMUP; i++)); do
    curl -s -o /dev/null -m 5 "$url" 2>/dev/null || true
  done
  echo "  warmed ${url}" >&2
done

for conc in "${CONCURRENCIES[@]}"; do
  for spec in "${ENDPOINTS[@]}"; do
    service="${spec%%|*}"
    rest="${spec#*|}"
    eppath="${rest%%|*}"
    url="${rest##*|}"
    base=$(( REQS_PER_CELL / conc ))
    rem=$(( REQS_PER_CELL % conc ))
    echo "cell service=${service} endpoint=${eppath} conc=${conc} reqs=${REQS_PER_CELL}" >&2
    w=0
    while [ "$w" -lt "$conc" ]; do
      n="$base"
      if [ "$w" -lt "$rem" ]; then n=$(( base + 1 )); fi
      worker_run "$url" "${TMPDIR}/w${w}.tmp" "$n" &
      w=$(( w + 1 ))
    done
    wait
    w=0
    while [ "$w" -lt "$conc" ]; do
      while IFS=, read -r ms code; do
        [ -n "$ms" ] || continue
        echo "${PASS_LABEL},${service},${eppath},${conc},${ms},${code}" >> "$OUT_CSV"
      done < "${TMPDIR}/w${w}.tmp"
      : > "${TMPDIR}/w${w}.tmp"
      w=$(( w + 1 ))
    done
  done
done

echo "wrote ${OUT_CSV} ($(($(wc -l < "$OUT_CSV") - 1)) rows)" >&2
