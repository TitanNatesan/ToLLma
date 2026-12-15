# ToLLma UI Workflow Evidence Index

All browser evidence lives in `/tmp` (NOT committed — screenshots/traces stay out of the repo per
change-management rules; nothing below contains passwords, API keys, tokens, or response secrets —
verified per-wave). Repo-side proof: green suites + reviewer verdicts + this index. Paths incorporate
wave prefixes; `count=0` API truths recorded per wave.

## Wave A (auth + route smoke)
- Harnesses: `waveA-baseline.js`, `waveA-auth.js`, `waveA-routes.js`, `waveA-login-retry.js`, `waveA-docs-probe.js`, `waveD3disc.js`, `waveD3count.js`
- Shots: `waveA-auth-A1-valid-login.png`, `waveA-auth-A7-login-after-logout.png`, `waveA-login-retry.png`, `waveA-docs.png`, `waveA-trust*.png`, `waveA-route*.png` (failures only)
- Key evidence: A1 503 CACHE_ERROR (D1) → fixed; A2–A5/A10 PASS; logged-in 19/19 render

## Wave B (providers/models/keys)
- Harnesses: `waveB-mock.js` (+`waveB-mock.log`, PID 1545813, retired post-Wave-H), `waveB-providers*.js`, `waveB-refresh.js`, `waveB-keys*.js`
- Shots: `waveB-P1-fail/discover/P5-composer.png`, `waveB2-*.png`, `waveB-keys-*.png`, `waveB-keys2-K4.png`
- Key evidence: validation success + 2 models; mock-disc-a registration; raw-once dialog; rotation

## Wave C (chat)
- Harnesses: `waveC-chat1..8.js`, `waveC-diag.js`, `waveClogindiag2.js`, `waveC-probe.js`, `waveD3*.js` (D3 strands: `waveD3r-stuck-{1,2}.png`, `waveD3*-evidence.png`, `waveD3flash-f{n}.png` ×30, `waveD3rel-*.png`, `waveD3seam*.png`, `waveD3for*.png`, `waveD3decisive*.png`)
- Shots: `waveC2-C3.png` (Response 2 of 2), `waveC4-C10b/C10d.png` (failed-state + retry), `waveD3c8-*.png`
- Key evidence: chunked paint `[13,106]`, 14 tok, copy length 26, count=0 cleanups

## Wave D (prompt logging)
- Harnesses: `waveD-{probe,main,main2,main3,list,final,drawer,drawer2,drawer3,restricted,capture,restore,enable,enable2,perm}.js`
- Shots: `waveD*.png`, `waveD2-*.png`, `waveD3-*.png`, `waveD3-D4f.png` (detail + redaction), `waveDf-*.png`
- Key evidence: PUT 200 settings toggle; row with request ID/tokens/latency/cost; OFF→no new rows

## Wave E (guardrails)
- Harnesses: `waveE-{inv,wizard,wizard2,wizard3,eval,crud,edit,enforce,test,matrix,obs,trig,trig2,cleanup}.js`
- Shots: `waveE*.png`, `waveE2-*.png` … `waveE5-*.png`, `waveEv-fp*.png` (`fp5.png` forgotten-password generic message — Wave-F2 evidence)
- Key evidence: block verdict + trigger entry (policy/version/reason/confidence); D4 empty-render shots

## Wave F1/F2/G (data modules, system modules, cross-module)
- Harnesses: `waveF1-{a..x3,evdel,list,clean,restore,doc}.js`, `waveF1-doc.txt` (147B fixture), `waveF2-{a,b,b2,c}.js`, `waveF2{abc}-*.png`, `waveG-{ab,a2,c,c2,c3,c4,de,f,f2,gh,h,h2,h3,h4,clean,clean2,list,convos,policy,key}.js`, `waveG*.png`, `waveD*.{js,png}` (D8: `waveD8*.{js,png}`, `waveD8{convos,key,policy}.json`, `waveD8f-*.png`, `waveD8decisive*`)
- Key evidence: per-wave tables in UI_TEST_RESULTS.md; D8 {4,1,5}→zeros JSON; usage==API match

## D3/D9/D11/D13 fix verification
- D9: `generation.spec.ts` 9/9 green (`/tmp/pw-fin4/`); D11: `waveD11*.js/png` + composer-reload 3/3 (`/tmp/pw-composer2/`); D13: manual deep-link probe (`waveNav-*.js/png`, redirect in ~1.5s); restart.spec 2/2 with real docker restart (`/tmp/pw-fin1/`, `/tmp/fin-restart.log`); auth-provider 7/7 (`/tmp/pw-authprov2/`, `/tmp/rerun-authprov3.log`); navigation reruns (`/tmp/pw-fin3/`, trace.zip + error-context.md preserved for the quarantine record)

## Wave H (full e2e)
- `npx playwright test --output=/tmp/pw-results` (exit 1: 220/28/34, 60m) + batch reruns `/tmp/pw-rerun*/`, `/tmp/waveR-*.log`, `/tmp/rerun-*.log`, `/tmp/probe-mock.js`; palette-logout standalone green
- Retained failure evidence: per-spec excerpts in UI_TEST_RESULTS Wave H section + trace zips under `/tmp/pw-fin3/` (navigation quarantine)

## Cleanup truth (API-verified per wave)
Conversations count=0 after every wave; own keys/pools/policies/facts deleted; logging restored OFF; mock provider intact (WaveB Mock, single live row); known leftovers: eval dataset `f9e839a6` (D7, no delete path), WAVNAV org (D15, no backend delete). Nothing else retained.
