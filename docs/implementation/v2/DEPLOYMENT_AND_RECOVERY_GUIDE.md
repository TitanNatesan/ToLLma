# Deployment & Recovery Guide (V2 Ops Verification)

Date: 2026-11-09. Branch `org`. Scope: backup/restore, compose readiness,
log hygiene, DNS-rebinding pinning, multi-replica stance. All commands run
from the repo root; never run restore commands against the live `tollms`
database — use isolated scratch DBs/volumes only.

## 1. Postgres backup / restore (verified 2026-11-09)

Backup is a read-only `pg_dump` custom-format dump; restore targets a fresh
scratch database; verification compares table counts, per-table row counts,
the Alembic head, and an app-level read through the backend container.

```bash
# 1. Dump schema+data of the live DB (read-only; runs inside the container)
docker exec tollms-postgres pg_dump -U postgres -d tollms \
  --format=custom --file=/tmp/tollms_verify_<TS>.dump

# 2. Restore into an isolated scratch DB (NEVER restore over tollms)
docker exec tollms-postgres dropdb -U postgres --if-exists tollms_verify_restore
docker exec tollms-postgres createdb -U postgres tollms_verify_restore
docker exec tollms-postgres pg_restore -U postgres -d tollms_verify_restore \
  --no-owner --no-acl /tmp/tollms_verify_<TS>.dump

# 3. Verify: table count + Alembic head must match on both DBs
docker exec tollms-postgres psql -U postgres -d tollms_verify_restore \
  -tAc "select count(*) from pg_tables where schemaname='public'; select version_num from alembic_version;"
docker exec tollms-postgres psql -U postgres -d tollms \
  -tAc "select count(*) from pg_tables where schemaname='public'; select version_num from alembic_version;"

# 4. Verify: per-table row counts must match exactly (prints only mismatches)
docker exec tollms-postgres bash -c \
  'for t in $(psql -U postgres -d tollms -tA -c "select relname from pg_stat_user_tables order by 1"); do
     c1=$(psql -U postgres -d tollms -tA -c "select count(*) from public.\"$t\"");
     c2=$(psql -U postgres -d tollms_verify_restore -tA -c "select count(*) from public.\"$t\"");
     if [ "$c1" != "$c2" ]; then echo "MISMATCH $t src=$c1 restore=$c2"; fi;
   done; echo CHECK_DONE'

# 5. Verify: app-level read against the restored DB (psycopg3, backend env)
docker exec tollms-backend python3 -c "
import os, psycopg
u = os.environ.get('POSTGRES_USER', 'postgres'); pw = os.environ.get('POSTGRES_PASSWORD')
conn = psycopg.connect(host='postgres', dbname='tollms_verify_restore', user=u, password=pw, connect_timeout=5)
print(conn.execute('select version_num from alembic_version').fetchone())
print(conn.execute('select count(*) from users').fetchone())"

# 6. Cleanup scratch (dump file + scratch DB)
docker exec tollms-postgres rm -f /tmp/tollms_verify_<TS>.dump
docker exec tollms-postgres dropdb -U postgres --if-exists tollms_verify_restore
```

Verified result: 100/100 tables restored, zero row-count mismatches, head
`325e07fea96b` on both DBs, app-level read OK.

## 2. Qdrant snapshot / restore (verified 2026-11-09)

Qdrant has no host port by design; all snapshot traffic goes through the
backend container (`http://qdrant:6333`). The flow below uses a scratch
collection so live `kb_chunks__*` collections are never touched.

```bash
# 1. Create scratch collection + seed points (backend container as jump host)
docker exec tollms-backend python3 - <<'PY'
import urllib.request, json
B = 'http://qdrant:6333'
def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(B + path, data=data, method=method,
                                 headers={'Content-Type': 'application/json'})
    r = urllib.request.urlopen(req, timeout=15)
    return r.status, json.loads(r.read().decode())
print(call('PUT', '/collections/verify_probe',
           {"vectors": {"size": 8, "distance": "Cosine"}}))
pts = [{"id": i, "vector": [0.1 * i] * 8, "payload": {"n": i}} for i in range(1, 6)]
print(call('PUT', '/collections/verify_probe/points?wait=true', {"points": pts}))
print(call('POST', '/collections/verify_probe/points/count', {"exact": True}))
PY

# 2. Create snapshot (records the snapshot name from the response)
curl -s -X POST http://localhost:6333/collections/verify_probe/snapshots
# NOTE: qdrant has no host port in compose; run the curl equivalents from
# inside tollms-backend (python urllib) as above, or add a temporary
# 127.0.0.1:6333:6333 port mapping for debugging only.

# 3. Download snapshot bytes, then delete the collection (disaster simulation)
# GET /collections/verify_probe/snapshots/<name> -> save to file
# DELETE /collections/verify_probe -> GET /collections shows it gone

# 4. Restore: recreate the empty collection, then upload the snapshot file
# POST /collections/verify_probe {"vectors": {"size": 8, "distance": "Cosine"}}
# POST /collections/verify_probe/snapshots/upload?priority=snapshot
#   (multipart form, field "snapshot", the .snapshot file bytes)

# 5. Verify: POST /collections/verify_probe/points/count {"exact": true}
#    must return the seeded count (5 in the verified run), spot-check payloads
#    via POST /collections/verify_probe/points/scroll.

# 6. Cleanup: DELETE each snapshot, then DELETE /collections/verify_probe
```

Verified result: 5 points → snapshot → delete → upload restore → count 5,
payloads intact. Scratch collection + snapshots deleted afterwards; live
`kb_chunks__*` collections untouched. Qdrant data survives container restart
(volume `qdrant_data`; verified via restart probe).

## 3. Compose readiness + rolling-restart order (verified 2026-11-09)

Healthcheck coverage: `postgres`, `backend`, `embd`, `ocr`, `laya`, `valkey`
report `healthy`; `qdrant` intentionally has no healthcheck (`test: NONE` —
the slim image ships no probe binary and the backend fails closed when
Qdrant is unreachable); `frontend` has no healthcheck (liveness = HTTP 307
on `/`). "All 8 healthy" therefore means: 6× `healthy` + qdrant serving
`/collections` + frontend serving `/`.

Restart one service at a time; run the functional probe before moving on.
Backend goes LAST so every dependency restart is observed through a live
backend; after the backend restart, verify boot + head + downstream reach.

| Order | `docker compose restart <svc>` | Functional probe |
|---|---|---|
| 1 qdrant | `restart qdrant` | backend-net `GET http://qdrant:6333/collections` 200, data persists |
| 2 embd | `restart embd` | backend-net `GET http://embd:8002/health` `{"status":"ok"}` |
| 3 ocr | `restart ocr` | backend-net `GET http://ocr:8003/health` `{"status":"ok"}` |
| 4 laya | `restart laya` | host `GET http://localhost:8001/health` `model_loaded:true` (allow ~30s model load) |
| 5 valkey | `restart valkey` | `docker exec tollms-valkey valkey-cli ping` → PONG; backend socket PING → +PONG |
| 6 frontend | `restart frontend` | host `GET http://localhost:3000/` → 307 (Next.js alive) |
| 7 postgres | `restart postgres` | `pg_isready`; backend `/health` stays ok (pool survives) |
| 8 backend | `restart backend` | host `GET http://localhost:8000/health` ok; `alembic heads` == DB `alembic_version`; backend-net qdrant/embd/ocr reachable |

## 4. Log hygiene check (verified 2026-11-09)

```bash
docker compose logs --no-log-prefix --since 60m > /tmp/tollms_logs.txt
# Secret shapes — expect 0 hits each (counts only, never print values):
for pat in 'sk-(live|test)-[A-Za-z0-9]{8,}' 'AKIA[0-9A-Z]{16}' \
  'BEGIN [A-Z ]*PRIVATE KEY' 'xox[bap]-' 'ghp_' 'gsk_' 'AIza' \
  'bearer [A-Za-z0-9._~+/-]{8,}'; do
  echo -n "$pat => "; grep -cE -e "$pat" /tmp/tollms_logs.txt
done
```

Verified result: 0 hits on every secret shape. Error lines seen were test
noise (401 missing-key probes, concurrent-test unique-constraint
collisions) plus the intentional N>1 embedding probe below — no leaks.

## 5. Known upstream quirk: embedding batch N>1

The external embedding provider behind `embd` returns exactly 1 vector for
multi-input requests (`provider returned 1 vectors for 8 inputs` → HTTP
502 from `/v1/embed`). Single-input requests work (768 dims, ~150–200ms).
The KB indexer already routes around this by calling `embed([text])` with
one chunk per call (`services/kb/indexing.py`). Do not "fix" by batching
indexer calls until the provider supports OpenAI-shape batch input; the
per-vector cost below already reflects the sequential path.

## 6. DNS-rebinding pinning (implemented 2026-11-09)

`services/tools/security.py::pinned_dns` scopes `socket.getaddrinfo` to the
validated hostname→IPs answer set for the request duration. `walk_redirects`
pins every hop (`pin_dns=True` default); `HttpxMcpTransport` re-validates +
pins per call. Full validated set is pinned (failover preserved), SNI/Host
untouched (no TLS breakage), re-resolved per request (no stale TTL).
Covered by `backend/tests/test_tool_dns_pinning.py` (5 tests).

## 7. Multi-replica stance: NOT_TESTED (single-instance assumptions)

- `services/generation.py::GenerationService._active` — active SSE
  generations + subscriber queues live in process memory; a second replica
  cannot serve reattach/subscribe for generations started elsewhere (needs
  sticky sessions; startup sweeps Valkey cached state, confirming the
  assumption). Labels multi-replica streaming NOT_TESTED.
- `services/prompt_logging/queue.py` — module-global bounded stdlib queue +
  worker thread per process; safe across replicas only via the DB partial
  unique index `uq_prompt_logs_request_delivery` (duplicate-suppressed) +
  sync fallback. NOT_TESTED under multi-replica load.
- `services/reliability/idempotency.py` — Valkey-backed (`SET NX` claims),
  shared across replicas by construction. NOT_TESTED live.
- Cache/session/provider-health state is Valkey-backed (shared); Postgres is
  the authority with Valkey as bypassable cache. NOT_TESTED live.

Do not claim multi-replica readiness: no second backend replica was run and
no sticky-session routing was configured or verified.
