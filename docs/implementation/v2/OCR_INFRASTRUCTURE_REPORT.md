# OCR Infrastructure Report

- Service: separate `api/ocr` app (POST /v1/extract, health/readiness), own `INTERNAL_OCR_TOKEN`, independent `OCR_*` config from `EMBD_*`.
- Default: Qwen-VL-OCR recommended (UNVERIFIED); capability-validated (`validate_ocr_capability` fail-closed).
- Routing: text-sufficiency gate → native extraction for reliable text PDFs; OCR for scanned/image/visual/insufficient content; never blanket-OCR.
- Schema: normalized extraction (text/pages/reading-order/headings/paragraphs/tables/bboxes/confidence/metadata/method/model provenance); per-item batch results; page/batch caps; partial failures; idempotent (key+hash).
- Pipeline: provenance (doc/version/page/method/model/timestamp/hash) preserved end-to-end for citations + reprocessing.
- Evals: CER/WER/completeness/reading-order/table-F1/provenance/validity/latency fixtures; readiness gate.
- BLOCKED: live OCR inference (no model access).
