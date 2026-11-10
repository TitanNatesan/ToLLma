# Self-Hosted RAG Architecture

Default pipeline (all local except the LLM answer step):

```text
Upload → validation (MIME/size/magic) → classification
  → native text extraction (PDFMiner-equivalent attachment engine)
  → per-page routing: sufficient native text kept; image-only pages
    rasterized in-memory (pypdfium2, 72–300 DPI, ≤50 pages, 120s cap)
  → local PaddleOCR (http://ocr:8003) for OCR pages
  → normalization → table-aware chunking (≤8000 chars/chunk, provenance+page)
  → local Qwen3-VL-Embedding-2B (http://embd:8002), 2048d L2 vectors
  → Qdrant `kb_chunks__qwen3-vl-embedding-2b` (cosine, tenant+model pinned)
  → retrieval (PG scope → embed query → Qdrant server-filtered search)
  → cited answer via OpenWebUI GPT-OSS (LLM ONLY — see isolation)
```

Query path: preprocess → local embed → Qdrant → chunks+citations → GPT-OSS.

## Key properties

- No silent fallback: local failure → explicit error (`MODEL_UNAVAILABLE`/
  422/503); ingestion marks `failed`, never stores partial docs as complete.
- No vector mixing: `check_space` refuses 768-vs-2048; per-model collections;
  migration dual-write/backfill/count-gated-cutover/retire preserved.
- Timeouts: ingest extract/index steps 600s cap, retrieve probe 120s cap
  (503 fail-closed on expiry).
- LLM isolation: RAG code imports no gateway/LLM adapters (static scan);
  hermetic default-deny transport proves HTTP only to embd/ocr hosts;
  `.env` has zero `OPENWEBUI_*`; OpenWebUI appears only in gateway
  CUSTOM/OPENAI provider adapters (LLM chat path).
- Old 768/nomic collection coexists untouched; new KB pins resolve to the
  2048 collection automatically.
