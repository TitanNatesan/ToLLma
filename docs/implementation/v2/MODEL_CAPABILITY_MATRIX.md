# Model Capability Matrix

## Qwen/Qwen3-VL-Embedding-2B @ 9f2f7e7 (embd default)

| Capability | Status |
|---|---|
| Text embeddings | VERIFIED live (card sims reproduced: 0.8137/0.5195/0.389/0.1096) |
| Image embeddings | VERIFIED live (joint space: match 0.7522 > random 0.0702) |
| Text↔image cross-modal retrieval | VERIFIED live (ordering test, socket-blocked) |
| Batch (N>1) | Works (200×2 live); oversized (129) → 422 |
| Determinism / finite / L2 norm 1.0 / dims 2048 | VERIFIED live |
| Instruction/prompt override | Supported (`instruction` param; default "Represent the user's input.") |
| Video embeddings | Supported by weights; NOT exposed (no API, no test) |
| 32K context | Weights support; reference impl truncates 8K — chunk below it |
| Full-res image latency (CPU) | ~11 min — background/batch only on CPU |
| MRL dims 64–2048 | Supported by weights; served native 2048 |

## PaddleOCR pp-ocrv5-mobile (ocr default)

| Capability | Status |
|---|---|
| Printed text (incl. rotated 15°, multi-col, unicode/CJK accents) | VERIFIED live (CER 0.0000, WER 0.0000; conf 0.93–0.99) |
| Tables (5/5 needles), mixed native/scan routing | VERIFIED live |
| Blank image | Fails closed (`no text detected`, per-item failed) |
| Corrupt/oversized/unsupported | Explicit VALIDATION_ERROR pre-inference |
| Handwriting / dense/small text | Degrades (fail-closed, never fabricated) |
| Word boxes / layout structure | Line text + scores only; no invented geometry |

## Not self-hostable (recorded, not substituted)

- `Qwen-VL-OCR`: DashScope API-only ID; zero Qwen repos on HF Hub match.
  Closest official weights: `Qwen/Qwen3-VL-2B-Instruct` (+ OCR prompt),
  bf16 4.25GB, CPU-hostile for generative decode (tens of s/page) —
  documented alternative, NOT implemented (operator chose PaddleOCR).
- Community GGUF/AWQ quants of the embedding model: unofficial, unused.
