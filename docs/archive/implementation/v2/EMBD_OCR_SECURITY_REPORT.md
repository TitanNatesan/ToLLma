# embd + OCR Security Report (infrastructure campaign)

| Area | Result |
|---|---|
| embd auth matrix (none/invalid/no-scheme/empty/whitespace/wrong-scheme) | all 401; presented secrets never echoed |
| embd error bodies / logs | no tokens/keys/`sk-`; no false "loaded" claims |
| embd internal-only | host `127.0.0.1:8002` refused; data routes Bearer-only |
| embd burst + isolation | 10-way burst + rapid-401s absorbed; per-request isolation, distinct vectors |
| ocr auth matrix (incl. anon `/ready` leaks no model identity) | all denied/minimal; 503 carries no inventory |
| ocr traversal / malformed | rejected without disk touch; zero TMPDIR residue (isolated TMPDIR verified) |
| ocr per-doc isolation | no cross-read between documents |
| ocr error truncation | ≤500 chars, no key leak |
| DNS pinning (shared layer) | per-connection pins, process-global lock, IPv6 4-tuple; TOCTOU retired |

No credentials committed, printed, or logged at any point (env-only via `~/.tollms-live-keys.env`, chmod 600, outside repo).
