#!/usr/bin/env bash
# RW-17 local differential harness: Python platform-workspace vs Rust edge.
#
# Read-only by construction: GET only, localhost only, no auth, no traffic
# switching. Compares HTTP codes + `status` words per endpoint, except
# /health/ready which is design-aware by contract (DIFF doc §3: shapes
# differ by design): py is migration-gated, rs is probe-based.
#
# Usage: ./scripts/differential/diff_edges.sh [--py URL] [--rs URL]
#   defaults: --py http://127.0.0.1:8000 --rs http://127.0.0.1:8101
# Exit: 0 iff every endpoint PASSes, 1 otherwise.
set -u

PY="http://127.0.0.1:8000"
RS="http://127.0.0.1:8101"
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

# ready_contracts <py_body> <rs_body> <pc> <rc> -> "py_c|rs_c|note"
# Design-aware /ready rule (NOT cross-edge equality):
#   py: code 200, has database+migration keys, migration expected==live
#   rs: code 200, has broker+catalog+invoke+valkey keys
ready_contracts() {
  python3 - "$1" "$2" "$3" "$4" <<'EOF'
import json,sys
def load(p):
    try: return json.load(open(p))
    except Exception as e: return {"_unparseable": str(e)[:80]}
py, rs = load(sys.argv[1]), load(sys.argv[2])
pc, rc = sys.argv[3], sys.argv[4]
notes = []
py_ok = (pc == "200" and isinstance(py, dict)
         and "database" in py and "migration" in py
         and isinstance(py.get("migration"), dict)
         and sorted(py["migration"].get("expected") or []) == sorted(py["migration"].get("live") or []))
if not py_ok:
    notes.append("py contract: want code 200 + database/migration keys + expected==live")
rs_ok = (rc == "200" and isinstance(rs, dict)
         and all(k in rs for k in ("broker", "catalog", "invoke", "valkey")))
if not rs_ok:
    notes.append("rs contract: want code 200 + broker/catalog/invoke/valkey keys")
print(f"{'PASS' if py_ok else 'FAIL'}|{'PASS' if rs_ok else 'FAIL'}|{' ; '.join(notes)}")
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
  if [ "$ep" = "/health/ready" ]; then
    rout="$(ready_contracts "$TMP/py.json" "$TMP/rs.json" "$pc" "$rc")"
    py_c="${rout%%|*}"; rrest="${rout#*|}"; rs_c="${rrest%%|*}"; rnote="${rrest#*|}"
    if [ "$py_c" = "PASS" ] && [ "$rs_c" = "PASS" ]; then status_v="PASS"; else status_v="FAIL"; fi
    [ -n "$rnote" ] && note="$note ; $rnote"
  else
    if [ -n "$ps" ] && [ "$ps" = "$rs_" ]; then status_v="PASS"; else status_v="FAIL"; fi
  fi
  if [ "$code_v" = "PASS" ] && [ "$status_v" = "PASS" ]; then v="PASS"; pass=$((pass+1));
  else v="FAIL"; fail=$((fail+1)); fi
  printf '%-14s | %-7s | %-7s | %-6s | %-10s | %-10s | %-6s | %s\n' \
    "$ep" "$pc" "$rc" "$code_v" "${ps:-?}" "${rs_:-?}" "$status_v" "$v"
  [ -n "$note" ] && [ "$note" != "|" ] && printf '%-14s   shape INFO: %s\n' "" "$note"
done
total=$((pass+fail))
echo "SUMMARY: $pass/$total endpoints PASS (py=$PY rs=$RS)"
[ "$fail" -eq 0 ]
