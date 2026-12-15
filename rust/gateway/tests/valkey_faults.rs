//! N-02 Wave-4: fault-injection against enabled-but-dead Valkey.
//!
//! Gap: existing fault tests use the disabled-cache proxy (`127.0.0.1:9`,
//! `enabled=false`) only. This file pins the documented polarity when Valkey
//! is *enabled* but dead: refused (`127.0.0.1:1`, fail-fast transport error),
//! unroutable (`10.255.255.1`, SYN-hang or fast ENETUNREACH by environment),
//! and hanging (accept-and-hold, never answers RESP). Zero `src/` changes:
//! every assertion pins behavior the oracle lines below already document.
//!
//! Oracle map (polarity pinned, not invented):
//! - `store.rs:4-6` — `None` = unreadable (fail-open paths); never raise for
//!   transport errors. Per-op enabled guards + `.ok()?`: `get` 210-216,
//!   `getdel` 218-228, `incr_by` 229-251, `incr_many` 252-282, `read_many`
//!   296-314, `read_many_raw` 315-330, `set_nx` 316-330, `ping` 388-402.
//! - `idempotency.rs:36-51` — shape/overlong keys 422 before any cache touch;
//!   `:230` — `set_nx -> None` fails open (`Ok(None)`, execute without
//!   dedup). `:176-187` missing/unparsable claim -> `Wait`; `:195-200`
//!   completed -> `Replay`; `:189-192` fingerprint mismatch -> 422.
//! - `limits.rs:269-270` unreadable rate window fails open; `:288-306`
//!   unreadable spend fails open (nothing to enforce); `:653-657` unreadable
//!   post-call counter skips the overbudget trip; `:666-719` `check_request`
//!   never raises. Explicit caps deny before any cache touch (`:259-265`,
//!   `limits.rs:1558-1616` pins the disabled-proxy twin).
//! - `live.rs` `ValkeyFallback`: transport outage -> 503 `spend ledger
//!   unreachable`; missing counter -> zero; corrupt counter -> 503.
//!   `check_pools` maps transport/non-2xx to `Err`
//!   503 (fail-open lives at the caller, `routes.rs:640-656`, via
//!   `PoolVerdict::default()` = no breach).
//! - `routes.rs:626-633` spend-gateway `Err` -> 503; `:686-701` broker
//!   failure -> 503 before any reservation exists.
//! - `upstream.rs:459-474` missing/blank `credential_ref` -> 422 before any
//!   network I/O.
//! - `breaker.rs:115-121` breaker is in-process memory (no `Cache` handle);
//!   trip/close in `:186-208` cannot be touched by a Valkey outage.

use gateway::{
    breaker::Breakers,
    error::{AppError, ErrorCode},
    idempotency::{self, ClaimStatus},
    limits,
    live::{HttpPorts, HttpPortsConfig},
    providers::{KeyContext, KeyPolicy, PoolChecker, PoolVerdict, SpendProvider},
    store::{Cache, MemoryCache, ValkeyCache},
    upstream::{CredentialRef, InvokeRequest, ReqwestUpstream, StreamUpstream},
};
use rust_decimal::Decimal;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Caller-side bound for dead-Valkey ops: fail-fast on refused, bounded wait
/// on hung/unroutable. Everything hang-sensitive here goes through a
/// `tokio::time::timeout` so a dead server can never stall the suite.
/// Suite cost: the hung test burns ~7s serial (one full budget per blocked
/// op) and the unroutable test up to ~9s worst-case single-threaded
/// (SYN-hang); parallel test threads mitigate wall-clock time.
const OUTAGE_BUDGET: Duration = Duration::from_secs(3);
/// Bound for each hung-server assertion: the server never replies, so each
/// costs the full budget waiting for the bound to fire (see the hung test).
const HUNG_OP_BUDGET: Duration = Duration::from_secs(1);
/// A hung server must stay silent past this: proves the op really blocked (no
/// accidental fast-`None` masking the hazard).
const HANG_PROOF: Duration = Duration::from_millis(300);

/// Enabled but connection-refused: fail-fast transport error on every op.
fn refused() -> ValkeyCache {
    // `store.rs:210-216` — the multiplexed connect fails, `.ok()?` -> None.
    ValkeyCache::new("redis://127.0.0.1:1", true).unwrap()
}

/// Enabled but unroutable: SYN-hang or fast ENETUNREACH by environment.
/// Always driven through `OUTAGE_BUDGET`, never awaited raw.
fn unroutable() -> ValkeyCache {
    ValkeyCache::new("redis://10.255.255.1:6379", true).unwrap()
}

fn disabled() -> ValkeyCache {
    ValkeyCache::new("redis://127.0.0.1:9", false).unwrap()
}

fn ports_with(broker: &str, valkey: ValkeyCache) -> HttpPorts {
    HttpPorts::new(HttpPortsConfig {
        invoke: "http://invoke".into(),
        broker: broker.into(),
        catalog: "http://catalog".into(),
        valkey,
        spend_snapshot_url: None,
        service_identity: "gateway/0.1.0".into(),
        service_secret: "s".into(),
        internal_token: "tok".into(),
        internal_timeout_ms: 500,
    })
}

fn ctx_with(policy: KeyPolicy) -> KeyContext {
    KeyContext {
        key_id: "k1".into(),
        user_id: "u1".into(),
        policy,
        ..Default::default()
    }
}

/// Accept-and-hold Valkey: completes the TCP handshake, never answers RESP,
/// never closes. Raw `Cache` ops stay pending (no internal deadline in
/// `store.rs:209-402`); only a caller-side bound recovers.
async fn hanging_valkey_url() -> String {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        while let Ok((sock, _)) = listener.accept().await {
            tokio::spawn(async move {
                tokio::time::sleep(Duration::from_secs(60)).await;
                drop(sock);
            });
        }
    });
    format!("redis://{addr}")
}

#[tokio::test]
async fn refused_valkey_reads_fail_open_and_writes_are_noops() {
    // `store.rs:4-6` + per-op guards: every read is None/false, every write
    // is a silent no-op, ping is false. Enabled-but-refused behaves exactly
    // like the disabled proxy the existing suite pins.
    let dead = refused();
    // Budget-wrapped: the fail-fast assertion is preserved, and a filtered
    // sandbox that hangs the SYN can only trip the expect, never the suite.
    assert!(tokio::time::timeout(OUTAGE_BUDGET, dead.get("vf:k"))
        .await
        .expect("refused Valkey must fail fast")
        .is_none());
    assert!(tokio::time::timeout(OUTAGE_BUDGET, dead.getdel("vf:k"))
        .await
        .expect("refused Valkey must fail fast")
        .is_none());
    assert!(
        tokio::time::timeout(OUTAGE_BUDGET, dead.incr_by("vf:k", 1, Some(60)))
            .await
            .expect("refused Valkey must fail fast")
            .is_none()
    );
    assert!(tokio::time::timeout(
        OUTAGE_BUDGET,
        dead.incr_many(&[("vf:k".into(), 1, Some(60))])
    )
    .await
    .expect("refused Valkey must fail fast")
    .is_none());
    assert!(
        tokio::time::timeout(OUTAGE_BUDGET, dead.read_many(&["vf:k".into()]))
            .await
            .expect("refused Valkey must fail fast")
            .is_none()
    );
    assert!(
        tokio::time::timeout(OUTAGE_BUDGET, dead.read_many_raw(&["vf:k".into()]))
            .await
            .expect("refused Valkey must fail fast")
            .is_none()
    );
    assert!(
        tokio::time::timeout(OUTAGE_BUDGET, dead.set_nx("vf:k", "v", 60))
            .await
            .expect("refused Valkey must fail fast")
            .is_none()
    );
    assert!(!tokio::time::timeout(OUTAGE_BUDGET, dead.ping())
        .await
        .expect("refused Valkey must fail fast"));
    tokio::time::timeout(OUTAGE_BUDGET, dead.set("vf:k", "v", Some(60)))
        .await
        .expect("refused Valkey must fail fast");
    tokio::time::timeout(OUTAGE_BUDGET, dead.set_keep_ttl("vf:k", "v"))
        .await
        .expect("refused Valkey must fail fast");
    tokio::time::timeout(OUTAGE_BUDGET, dead.del("vf:k"))
        .await
        .expect("refused Valkey must fail fast");
    assert!(tokio::time::timeout(OUTAGE_BUDGET, dead.get("vf:k"))
        .await
        .expect("refused Valkey must fail fast")
        .is_none());
}

#[tokio::test]
async fn refused_valkey_idempotency_executes_and_keeps_shape_422s() {
    // `idempotency.rs:230`: set_nx -> None fails open (execute, no dedup).
    // Shape checks (`:36-51`) run before any cache touch, so they still 422.
    let dead = refused();
    assert!(
        tokio::time::timeout(OUTAGE_BUDGET, idempotency::begin(&dead, "k", None, "fp"))
            .await
            .expect("refused Valkey must fail fast")
            .unwrap()
            .is_none()
    );
    assert!(tokio::time::timeout(
        OUTAGE_BUDGET,
        idempotency::begin(&dead, "k", Some("idem-ok"), "fp")
    )
    .await
    .expect("refused Valkey must fail fast")
    .unwrap()
    .is_none());
    assert!(tokio::time::timeout(
        OUTAGE_BUDGET,
        idempotency::begin(&dead, "k", Some("bad key!"), "fp")
    )
    .await
    .expect("refused Valkey must fail fast")
    .is_err());
    let long = "x".repeat(129);
    assert!(tokio::time::timeout(
        OUTAGE_BUDGET,
        idempotency::begin(&dead, "k", Some(long.as_str()), "fp")
    )
    .await
    .expect("refused Valkey must fail fast")
    .is_err());
}

#[tokio::test]
async fn refused_valkey_limits_allow_but_explicit_zero_cap_denies() {
    // `limits.rs:269-270,288-306`: unreadable counters fail open. Explicit
    // zero caps deny before any cache touch (`:259-265`; `limits.rs:1558-1616`
    // pins the disabled-proxy twin of this test).
    let dead = refused();
    let est: Decimal = "10".parse().unwrap();
    let now = chrono::Utc::now();
    let ctx = ctx_with(KeyPolicy {
        rpm: Some(1),
        max_budget_usd: Some("1".parse::<Decimal>().unwrap()),
        ..Default::default()
    });
    let d = tokio::time::timeout(
        OUTAGE_BUDGET,
        limits::check_request(&dead, &ctx, "p", "m", 10, &est, Some("r1"), None, &now),
    )
    .await
    .expect("refused Valkey must fail fast");
    assert!(d.allowed);
    let ctx0 = ctx_with(KeyPolicy {
        rpm: Some(0),
        ..Default::default()
    });
    let d = tokio::time::timeout(
        OUTAGE_BUDGET,
        limits::check_request(
            &dead,
            &ctx0,
            "p",
            "m",
            0,
            &Decimal::ZERO,
            Some("r9"),
            None,
            &now,
        ),
    )
    .await
    .expect("refused Valkey must fail fast");
    assert!(!d.allowed);
    assert_eq!(d.status_code, 429);
    assert!(d.retry_after.is_some());
}

#[tokio::test]
async fn pool_check_transport_failure_is_err_503_and_default_is_no_breach() {
    // `live.rs:450-486`: transport/non-2xx -> Err 503 (fail-open lives at the
    // caller, `routes.rs:640-656`, which substitutes `PoolVerdict::default()`).
    // Routes are NOT constructed here by design; only the Err mapping is pinned.
    let p = ports_with("http://127.0.0.1:1", disabled());
    let err = p
        .check_pools(
            "k1",
            "u1",
            Some("o1"),
            Decimal::ZERO,
            "req-pool-1",
            Some(500),
        )
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    // The fail-open substitute carries no breach (mirrors
    // `live::tests::pool_check_failures_are_errors_never_faked_breaches`).
    assert!(!PoolVerdict::default().breached);
}

#[tokio::test]
async fn spend_valkey_fallback_outage_is_503() {
    // `live.rs`: refused Valkey (transport unavailable) -> 503, never a
    // silent zero. A missing counter on a reachable store is zero instead
    // (pinned by `fallback_spend_missing_counter_is_zero` in `live.rs`).
    let p = ports_with("http://catalog", refused());
    let ctx = ctx_with(KeyPolicy::default());
    let err = tokio::time::timeout(OUTAGE_BUDGET, p.spend_since(&ctx, "req-spend-1", Some(500)))
        .await
        .expect("refused Valkey must fail fast")
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
}

#[tokio::test]
async fn hung_valkey_blocks_raw_ops_until_caller_bound_fires() {
    // Honest property: `ValkeyCache` carries no internal deadline
    // (`store.rs:209-402` awaits the multiplexed connection directly), so a
    // hung server blocks every raw op below. `limits`/`idempotency` await
    // `Cache` with no caller-side timeout either (refused fails open fast,
    // hung would hang forever) — the bound here is test-side only, and each
    // assertion pins the block (Elapsed), never a fail-open value.
    // REQUEST (future work, out of scope here): bound `Cache` use on the
    // money path with a caller-side deadline, or add an internal deadline in
    // `store.rs`, so a hung Valkey degrades to the documented fail-open
    // (`None`) / fail-closed (503) values instead of pending forever.
    let hang = ValkeyCache::new(&hanging_valkey_url().await, true).unwrap();
    // Raw op stays pending past HANG_PROOF (no fast-None masking the hazard).
    assert!(tokio::time::timeout(HANG_PROOF, hang.get("vf:hang"))
        .await
        .is_err());
    // Every sibling op blocks the same way: the caller bound fires (no data,
    // no hang). Elapsed is the assertion — no op ever resolves a value.
    assert!(
        tokio::time::timeout(HUNG_OP_BUDGET, hang.incr_by("vf:hang", 1, Some(60)))
            .await
            .is_err()
    );
    assert!(
        tokio::time::timeout(HUNG_OP_BUDGET, hang.set_nx("vf:hang", "v", 60))
            .await
            .is_err()
    );
    assert!(
        tokio::time::timeout(HUNG_OP_BUDGET, hang.read_many(&["vf:hang".into()]))
            .await
            .is_err()
    );
    assert!(
        tokio::time::timeout(HUNG_OP_BUDGET, hang.read_many_raw(&["vf:hang".into()]))
            .await
            .is_err()
    );
    assert!(tokio::time::timeout(
        HUNG_OP_BUDGET,
        hang.incr_many(&[("vf:hang".into(), 1, Some(60))])
    )
    .await
    .is_err());
    assert!(tokio::time::timeout(HUNG_OP_BUDGET, hang.getdel("vf:hang"))
        .await
        .is_err());
    assert!(tokio::time::timeout(HUNG_OP_BUDGET, hang.ping())
        .await
        .is_err());
    assert!(tokio::time::timeout(
        HUNG_OP_BUDGET,
        idempotency::begin(&hang, "k", Some("idem-hang"), "fp"),
    )
    .await
    .is_err());
}

#[tokio::test]
async fn unroutable_valkey_never_hangs_past_budget_and_never_returns_data() {
    // 10.255.255.1: SYN-hang or fast ENETUNREACH by environment. Either way
    // the op stays data-free inside OUTAGE_BUDGET (None) or the bound fires.
    let dead = unroutable();
    // Either arm passes, and neither is vacuous: Ok asserts data-free, Err
    // asserts the bound really fired inside OUTAGE_BUDGET + slop.
    let slop = Duration::from_secs(2);
    let start = Instant::now();
    if let Ok(v) = tokio::time::timeout(OUTAGE_BUDGET, dead.get("vf:dark")).await {
        assert!(v.is_none());
    } else {
        eprintln!("unroutable get: bound fired after {:?}", start.elapsed());
        assert!(start.elapsed() < OUTAGE_BUDGET + slop);
    }
    let start = Instant::now();
    if let Ok(v) = tokio::time::timeout(OUTAGE_BUDGET, dead.ping()).await {
        assert!(!v);
    } else {
        eprintln!("unroutable ping: bound fired after {:?}", start.elapsed());
        assert!(start.elapsed() < OUTAGE_BUDGET + slop);
    }
    let start = Instant::now();
    if let Ok(r) = tokio::time::timeout(
        OUTAGE_BUDGET,
        idempotency::begin(&dead, "k", Some("idem-dark"), "fp"),
    )
    .await
    {
        assert!(r.is_ok_and(|c| c.is_none()));
    } else {
        eprintln!("unroutable begin: bound fired after {:?}", start.elapsed());
        assert!(start.elapsed() < OUTAGE_BUDGET + slop);
    }
}

#[tokio::test]
async fn memory_loss_converts_wait_and_replay_back_to_execute() {
    // Simulated loss-during-op on MemoryCache: `del` drops the claim row, the
    // next duplicate re-claims (Execute) instead of waiting/replaying.
    // `begin` runs set_nx first (`idempotency.rs:169-175`): a missing row is a
    // fresh claim, so Valkey durability is the at-most-once backstop.
    let c = MemoryCache::new();
    let fp = "fp-loss";
    let claim = idempotency::begin(&c, "k", Some("idem-loss"), fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(claim.status, ClaimStatus::Execute);
    // In-flight duplicate waits (`:176-187,220-225`).
    let dup = idempotency::begin(&c, "k", Some("idem-loss"), fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(dup.status, ClaimStatus::Wait);
    // Loss of the in-flight row -> re-claim (Execute), not Wait.
    c.del(&claim.redis_key).await;
    let reloss = idempotency::begin(&c, "k", Some("idem-loss"), fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(reloss.status, ClaimStatus::Execute);
    // Completed replays with zero touch ...
    idempotency::complete(&c, &reloss.redis_key, fp, &serde_json::json!({"ok": true})).await;
    let rep = idempotency::begin(&c, "k", Some("idem-loss"), fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(rep.status, ClaimStatus::Replay);
    // ... until the completed row is lost too -> re-executes.
    c.del(&rep.redis_key).await;
    let again = idempotency::begin(&c, "k", Some("idem-loss"), fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(again.status, ClaimStatus::Execute);
}

#[tokio::test]
async fn recovery_pre_outage_claims_replay_after_disabled_outage() {
    // Disabled->enabled transition with two caches: pre-outage MemoryCache
    // claims complete and replay correctly (the in-module replay unit tests
    // cover the primitive; this pins the outage-recovery ordering).
    let mem = MemoryCache::new();
    let fp = idempotency::fingerprint_value(&serde_json::json!({"m": 1}));
    let claim = idempotency::begin(&mem, "k", Some("idem-rec"), &fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(claim.status, ClaimStatus::Execute);
    // Outage window: the disabled store executes without dedup (`:230` twin).
    let dark = disabled();
    assert!(idempotency::begin(&dark, "k", Some("idem-rec"), &fp)
        .await
        .unwrap()
        .is_none());
    // Recovery: the pre-outage claim completes, later duplicates replay.
    idempotency::complete(
        &mem,
        &claim.redis_key,
        &fp,
        &serde_json::json!({"ok": true}),
    )
    .await;
    let replay = idempotency::begin(&mem, "k", Some("idem-rec"), &fp)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(replay.status, ClaimStatus::Replay);
    let out = idempotency::replay_response(replay.stored.as_ref().unwrap());
    assert_eq!(out["ok"], serde_json::json!(true));
    assert_eq!(out["replayed"], serde_json::json!(true));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 8)]
async fn concurrent_outage_all_execute_without_panic_or_deadlock() {
    // 32 tasks against the refused store: every idempotency claim fails open
    // via the transport-error path (not the disabled short-circuit) and every
    // limit check allows (`limits.rs:666-719` never raises). Refused is still
    // fast, with no panic or deadlock under fan-out.
    let dark = refused();
    let est: Decimal = "0.05".parse().unwrap();
    let now = chrono::Utc::now();
    let mut handles = Vec::new();
    for i in 0..32 {
        let d = dark.clone();
        handles.push(tokio::spawn(async move {
            let key = format!("idem-conc-{i}");
            let rid = format!("r{i}");
            let claim =
                tokio::time::timeout(OUTAGE_BUDGET, idempotency::begin(&d, "k", Some(&key), "fp"))
                    .await
                    .expect("refused must fail fast")
                    .unwrap();
            assert!(claim.is_none());
            let ctx = ctx_with(KeyPolicy {
                rpm: Some(1000),
                max_budget_usd: Some("100".parse::<Decimal>().unwrap()),
                ..Default::default()
            });
            let dec = tokio::time::timeout(
                OUTAGE_BUDGET,
                limits::check_request(&d, &ctx, "p", "m", 10, &est, Some(&rid), None, &now),
            )
            .await
            .expect("refused must fail fast");
            assert!(dec.allowed);
        }));
    }
    for h in handles {
        h.await.unwrap();
    }
}

#[tokio::test]
async fn breaker_trips_and_closes_independent_of_valkey_outage() {
    // `breaker.rs:115-121`: in-process memory, no Cache handle — a Valkey
    // outage cannot touch it. Trip on provider timeouts, close on success,
    // local denies never trip, all while a dark store fails open alongside.
    let dark = disabled();
    assert!(!dark.ping().await);
    let b = Breakers::new();
    for _ in 0..5 {
        b.on_failure(Some("prov"), Some(&AppError::timeout("t")));
    }
    assert!(!b.allow(Some("prov")));
    assert!(b.allow(Some("other")));
    b.on_success(Some("prov"));
    assert!(b.allow(Some("prov")));
    for _ in 0..10 {
        b.on_failure(Some("deny"), Some(&AppError::validation("bad")));
    }
    assert!(b.allow(Some("deny")));
    assert!(dark.get("vf:breaker").await.is_none());
}

#[tokio::test]
async fn credref_shape_422s_hold_with_zero_wire() {
    // `upstream.rs:459-474`: missing/blank ref 422s before any network I/O.
    // The counting blackhole proves zero wire even with a live-looking URL.
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let hits: Arc<Mutex<u64>> = Arc::new(Mutex::new(0));
    let h = hits.clone();
    tokio::spawn(async move {
        while let Ok((sock, _)) = listener.accept().await {
            *h.lock().unwrap() += 1;
            drop(sock);
        }
    });
    let up = ReqwestUpstream::new(&format!("http://{addr}"), "tok");
    for req in [
        InvokeRequest::default(),
        InvokeRequest {
            credential_ref: Some(CredentialRef {
                reference: "   ".into(),
                expires_at: None,
            }),
            ..Default::default()
        },
    ] {
        let err = up.invoke_once(&req, 5.0).await.unwrap_err();
        assert_eq!(err.status, 422);
        assert_eq!(err.code, ErrorCode::ValidationError);
    }
    assert_eq!(*hits.lock().unwrap(), 0);
}
