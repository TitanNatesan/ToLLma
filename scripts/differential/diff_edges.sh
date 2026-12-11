#!/usr/bin/env bash
# RW-17 local differential harness: Python edge vs Rust shadow edge.
#
# Read-only by construction: GET only, localhost only, no auth, no traffic
# switching. Compares HTTP codes + `status` words per endpoint and reports
# shape deltas as INFO (shapes differ by design, see DIFF doc §3).
#
# Usage: ./scripts/differential/diff_edges.sh [--py URL] [--rs URL]
#   defaults: --py http://127.0.0.1:8101 --rs http://127.0.0.1:8103
# Exit: 0 iff every endpoint PASSes, 1 otherwise.
set -u

PY="http://127.0.0.1:8101"
RS="http://127.0.0.1:8103"
ENDPOINTS="/health /health/ready /health/cache"

while [ $# -gt 0 ]; do
  case "$1" in
    --py) PY="${2:?}"; shift 2;;
    --rs) RS="${2:?}"; shift 2;;
    *) echo "unknown arg: $1 (want --py URL / --rs URL)" >&2; exit 2;;
  esac
done

# Local-only guard: refuse anything that is not loopback.
for u in "$PY" "$RS"; do
  host="$(printf '%s' "$u" | sed -e 's#^[a-z]*://##' -e 's#/.*##' -e 's#:.*##')"
  case "$host" in
    127.*|localhost|::1) ;;
    *) echo "REFUSED: non-loopback host '$host' (local-only harness)" >&2; exit 2;;
  esac
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# get <base> <path> <out_body> -> prints HTTP code (000 on transport failure)
get() {
  curl -s -m 5 --get --proto '=http' -o "$3" -w "%{http_code}" "$1$2" 2>/dev/null || printf '000'
}

# cmp_status <py_body> <rs_body> -> "py_status|rs_status|SHAPE_DELTA|shape_note"
shape() {
  python3 - "$1" "$2" <<'EOF'
import json,sys
def load(p):
    try: return json.load(open(p))
    except Exception as e: return {"_unparseable": str(e)[:80]}
py, rs = load(sys.argv[1]), load(sys.argv[2])
ps = py.get("status") if isinstance(py, dict) else None
rs_ = rs.get("status") if isinstance(rs, dict) else None
dpk = sorted(py.keys()) if isinstance(py, dict) else []
drk = sorted(rs.keys()) if isinstance(rs, dict) else []
only_py = sorted(set(dpk) - set(drk))
only_rs = sorted(set(drk) - set(dpk))
note = []
if only_py: note.append("py-only keys: " + ",".join(only_py))
if only_rs: note.append("rs-only keys: " + ",".join(only_rs))
print(f"{ps}|{rs_}|{'|'.join(note)}")
EOF
}

pass=0; fail=0
printf '%-14s | %-7s | %-7s | %-6s | %-10s | %-10s | %-6s | %s\n' \
  "endpoint" "py_code" "rs_code" "codes" "py_status" "rs_status" "status" "verdict"
for ep in $ENDPOINTS; do
  pc="$(get "$PY" "$ep" "$TMP/py.json")"
  rc="$(get "$RS" "$ep" "$TMP/rs.json")"
  if [ "$pc" = "200" ] && [ "$rc" = "200" ]; then code_v="PASS"; else code_v="FAIL"; fi
  # shellcheck disable=SC2034
  out="$(shape "$TMP/py.json" "$TMP/rs.json")"
  ps="${out%%|*}"; rest="${out#*|}"; rs_="${rest%%|*}"; note="${rest#*|}"
  if [ -n "$ps" ] && [ "$ps" = "$rs_" ]; then status_v="PASS"; else status_v="FAIL"; fi
  if [ "$code_v" = "PASS" ] && [ "$status_v" = "PASS" ]; then v="PASS"; pass=$((pass+1));
  else v="FAIL"; fail=$((fail+1)); fi
  printf '%-14s | %-7s | %-7s | %-6s | %-10s | %-10s | %-6s | %s\n' \
    "$ep" "$pc" "$rc" "$code_v" "${ps:-?}" "${rs_:-?}" "$status_v" "$v"
  [ -n "$note" ] && [ "$note" != "|" ] && printf '%-14s   shape INFO: %s\n' "" "$note"
done
total=$((pass+fail))
echo "SUMMARY: $pass/$total endpoints PASS (py=$PY rs=$RS)"
[ "$fail" -eq 0 ]
