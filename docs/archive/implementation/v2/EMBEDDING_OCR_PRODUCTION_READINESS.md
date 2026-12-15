# Embedding/OCR Production Readiness

Date: 2026-11-09. Evidence: live inference throughout; no mocks on verified paths.

## Verdicts

- **Internal embedding: VERIFIED.** `nomic-embed-text:latest`, 768d, served by embd :8002 (healthy, ready=true, 768d live post-rebuild). Positive/negative/security/concurrency/resilience all green. Two fixes landed (readiness probe, adapter-kind 422).
- **External embedding: VERIFIED WITH CONDITIONS.** nomic/OpenAI/Gemini verified live; Bedrock blocked on IAM grant; gemini-004 retired (successor verified). Conditions: exact provider ids (tags mandatory); single-input callers (N>1 fail-closed upstream).
- **OCR: VERIFIED WITH CONDITIONS.** Real inference proven (CER 0.000–0.040, full pipeline, fail-closed matrix green, 1 fix landed). Condition: current endpoint is the test-configured OpenWebUI vision deployment — acceptable and documented, but an operator should confirm it as the production endpoint or substitute a dedicated VLM (env-only change, no code).
- **OCR-to-RAG workflow: VERIFIED.** Text/scanned/mixed/native PDFs end-to-end with citations; failure/recovery paths explicit.

## Distinguishing local vs production

- Verified in deployed compose topology (backend→embd/ocr→Qdrant over service DNS), not just health checks.
- Real model inference in every PASS row; hermetic tests labeled as such.
- Infrastructure ready: images rebuilt with fixes, health/ready accurate (embd probes adapter; ocr fails closed on unconfirmed model).
- Operator tasks: IAM grant (Bedrock, optional), dedicated VLM decision, Qdrant sizing/backup sign-off, key rotation (env-only).

No READY without qualification is claimed for vendor Qwen models (UNVERIFIED, fail-closed) — correctly out of scope for this verdict.
