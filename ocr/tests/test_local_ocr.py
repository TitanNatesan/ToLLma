"""Local PaddleOCR adapter: hermetic validation edges + live battery.

Hermetic tests need no models (validation runs before any model load).
Live tests need the pinned PaddleOCR bundle cached (or downloadable); they
skip cleanly otherwise — never mocked on live paths. Live tests record
CER/WER + latency (stdout summary) for the README/report table.
"""

import asyncio
import base64
import os
import time

import pytest

from ocr.engine.adapters import (
    LOCAL_MAX_IMAGE_BYTES,
    LOCAL_MAX_IMAGE_DIM,
    PINNED_LOCAL_MODEL,
    PaddleOCRExtractor,
    _warmup_fixture_png,
    validate_local_image,
)

MODEL_ID = os.environ.get("OCR_MODEL", PINNED_LOCAL_MODEL)


def _run(coro):
    return asyncio.run(coro)


# --- fixture rendering (PIL only, in memory) ---------------------------------

def _font(size):
    from PIL import ImageFont

    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _cjk_font(size):
    """Real CJK font; None when the box has none (CJK case then skips)."""
    from PIL import ImageFont

    for path, indices in (
            ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
             [0, 1, 2, 3]),
            ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
             [0, 1, 2, 3])):
        if os.path.exists(path):
            for index in indices:
                try:
                    return ImageFont.truetype(path, size, index=index)
                except Exception:
                    continue
    return None


def _render_png(lines, size=48, rotate=0, width=1400, fonts=None):
    from io import BytesIO

    from PIL import Image, ImageDraw

    default = _font(size)
    fonts = fonts or [default] * len(lines)
    # Autosize: every line must be fully visible (no silent clipping that
    # CER would then blame on the model).
    probe = Image.new("RGB", (8, 8), "white")
    probe_draw = ImageDraw.Draw(probe)
    need = max(probe_draw.textbbox((0, 0), line, font=f)[2]
               for line, f in zip(lines, fonts)) + 120
    width = max(width, need)
    height = 80 + len(lines) * (size + 30)
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    for i, (line, f) in enumerate(zip(lines, fonts)):
        draw.text((60, 50 + i * (size + 30)), line, fill="black", font=f)
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _cer(ref, hyp):
    import re

    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    ref, hyp = norm(ref), norm(hyp)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, rc in enumerate(ref, 1):
        cur = [i]
        for j, hc in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / max(len(ref), 1)


def _wer(ref, hyp):
    r, h = ref.split(), hyp.split()
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, w in enumerate(r, 1):
        cur = [i]
        for j, v in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (w != v)))
        prev = cur
    return prev[-1] / len(r)


# --- hermetic validation edges (no models, no network, no disk) --------------

def test_empty_image_fails_closed():
    with pytest.raises(Exception) as ei:
        validate_local_image(b"", "image/png")
    assert "empty" in str(ei.value).lower()


def test_oversized_bytes_fail_closed():
    with pytest.raises(Exception) as ei:
        validate_local_image(b"x" * (LOCAL_MAX_IMAGE_BYTES + 1), "image/png")
    assert "byte cap" in str(ei.value)


def test_unsupported_mime_fails_closed():
    png = _render_png(["hello"])
    with pytest.raises(Exception) as ei:
        validate_local_image(png, "image/svg+xml")
    assert "unsupported" in str(ei.value).lower()


def test_corrupt_bytes_fail_closed():
    with pytest.raises(Exception) as ei:
        validate_local_image(b"not-an-image-at-all" * 100, "image/png")
    assert "corrupt" in str(ei.value).lower() or "decode" in str(ei.value).lower()


def test_oversized_dimensions_fail_closed():
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGB", (LOCAL_MAX_IMAGE_DIM + 100, 20), "white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    with pytest.raises(Exception) as ei:
        validate_local_image(buf.getvalue(), "image/png")
    assert "dimensions" in str(ei.value).lower()


def test_validation_errors_carry_validation_code():
    from ocr.core.exceptions import ValidationError

    for bad, mime in [(b"", "image/png"), (b"junk" * 50, "image/png"),
                      (_render_png(["x"]), "application/pdf")]:
        try:
            validate_local_image(bad, mime)
            raise AssertionError("must fail closed")
        except ValidationError as exc:
            assert exc.code.value == "VALIDATION_ERROR"


def test_validation_runs_before_model_load():
    """Hermetic failures never touch models: _load must not be called."""
    ext = PaddleOCRExtractor(model=MODEL_ID)
    calls = []
    ext._load = lambda: calls.append(1) or (_ for _ in ()).throw(
        AssertionError("models must not load on validation failure"))
    with pytest.raises(Exception):
        _run(ext.extract([b"corrupt-bytes"], model=MODEL_ID))
    assert calls == []


def test_model_mismatch_never_substitutes():
    ext = PaddleOCRExtractor(model=MODEL_ID)
    with pytest.raises(Exception) as ei:
        _run(ext.extract([b"x"], model="some-other-model"))
    assert "substitute" in str(ei.value).lower()


def test_no_text_image_fails_closed_without_models():
    """Blank page → explicit 'no text detected' (stubbed inference)."""

    class _Blank:
        def predict(self, arr):
            return [{"rec_texts": [], "rec_scores": [], "rec_boxes": []}]

    from PIL import Image
    from io import BytesIO

    buf = BytesIO()
    Image.new("RGB", (800, 600), "white").save(buf, format="PNG")
    ext = PaddleOCRExtractor(model=MODEL_ID)
    ext._load = lambda: _Blank()
    with pytest.raises(Exception) as ei:
        _run(ext.extract([buf.getvalue()], model=MODEL_ID))
    assert "no text detected" in str(ei.value).lower()


def test_require_ocr_false_until_warmup():
    from ocr.engine.types import ExtractionNotCapableError

    with pytest.raises(ExtractionNotCapableError):
        PaddleOCRExtractor(model=MODEL_ID).require_ocr()


def test_health_false_until_warmup_never_raises():
    ext = PaddleOCRExtractor(model=MODEL_ID)
    health = _run(ext.health())
    assert health.ok is False and health.latency_ms >= 0


def test_zero_disk_on_validation_path(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    for bad in (b"", b"junk-data" * 100):
        try:
            validate_local_image(bad, "image/png")
        except Exception:
            pass
    assert os.listdir(tmp_path) == []


# --- live battery (gated on the pinned bundle) -------------------------------

_live_extractor = None


def _local_or_skip():
    """Warmed local extractor, or skip when models are unavailable."""
    global _live_extractor
    if _live_extractor is not None and _live_extractor.warmed_up:
        return _live_extractor
    try:
        import paddleocr  # noqa: F401
    except Exception as exc:
        pytest.skip(f"paddleocr not installed: {exc}")
    ext = PaddleOCRExtractor(model=MODEL_ID)
    ok = ext.warmup()
    if not ok:
        pytest.skip("pinned PaddleOCR bundle unavailable (no cache, offline?)")
    _live_extractor = ext
    return ext


def _live_extract(images, mime_type="image/png"):
    ext = _local_or_skip()
    start = time.monotonic()
    result = _run(ext.extract(images, model=MODEL_ID, mime_type=mime_type))
    return result, time.monotonic() - start


def test_live_clear_print_cer():
    lines = ["The quick brown fox jumps over the lazy dog 0123456789",
             "Pack my box with five dozen liquor jugs and invoices"]
    result, latency = _live_extract([_render_png(lines)])
    ref = " ".join(lines)
    cer, wer = _cer(ref, result.text), _wer(ref, result.text)
    print(f"\n[LIVE] clear-print CER={cer:.4f} WER={wer:.4f} latency={latency:.2f}s")
    assert result.pages and result.reading_order == [1]
    assert all(b.confidence is not None for p in result.pages for b in p.blocks)
    assert cer < 0.10, f"CER {cer:.4f} too high:\n{result.text!r}"


def test_live_rotated_page():
    lines = ["Rotation tolerance check 9876543210"]
    result, latency = _live_extract([_render_png(lines, rotate=15)])
    cer = _cer(lines[0], result.text)
    print(f"\n[LIVE] rotated-15deg CER={cer:.4f} latency={latency:.2f}s")
    assert cer < 0.30, f"CER {cer:.4f} too high:\n{result.text!r}"


def test_live_table_cells_found():
    rows = ["Item | Qty | Price", "Apples | 12 | 3.50",
            "Bread | 2 | 1.20", "Milk | 1 | 0.99"]
    result, latency = _live_extract([_render_png(rows, size=44)])
    print(f"\n[LIVE] table latency={latency:.2f}s text={result.text!r}")
    for needle in ("Apples", "12", "Bread", "Milk", "0.99"):
        assert needle in result.text, f"missing {needle!r}:\n{result.text!r}"


def test_live_multi_column_both_present():
    # Two-column layout: both columns must be extracted.
    from io import BytesIO

    from PIL import Image, ImageDraw

    font = _font(44)
    img = Image.new("RGB", (1400, 500), "white")
    draw = ImageDraw.Draw(img)
    left = ["LEFT COLUMN alpha", "second left line beta"]
    right = ["RIGHT COLUMN gamma", "second right line delta"]
    for i, line in enumerate(left):
        draw.text((60, 60 + i * 90), line, fill="black", font=font)
    for i, line in enumerate(right):
        draw.text((760, 60 + i * 90), line, fill="black", font=font)
    buf = BytesIO()
    img.save(buf, format="PNG")
    result, latency = _live_extract([buf.getvalue()])
    print(f"\n[LIVE] multi-column latency={latency:.2f}s text={result.text!r}")
    for needle in ("alpha", "beta", "gamma", "delta"):
        assert needle in result.text, f"missing {needle!r}"


def test_live_unicode_mixed_lang():
    cjk = _cjk_font(52)
    if cjk is None:
        pytest.skip("no CJK font on this box")
    latin = _font(52)
    lines = ["Caf\u00e9 na\u00efve r\u00e9sum\u00e9 123",
             "Gr\u00f6\u00dfe \u00dcbung \u00c4pfel",
             "\u4e2d\u6587\u6d4b\u8bd5 English mix"]
    result, latency = _live_extract(
        [_render_png(lines, size=52, fonts=[latin, latin, cjk])])
    print(f"\n[LIVE] unicode latency={latency:.2f}s text={result.text!r}")
    assert "123" in result.text
    assert any(w in result.text for w in ("Caf", "Gr", "Apfel")), result.text
    assert "\u4e2d\u6587" in result.text, \
        f"CJK not recognized:\n{result.text!r}"


def test_live_no_text_image_fails_closed():
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (800, 600), "white").save(buf, format="PNG")
    ext = _local_or_skip()
    with pytest.raises(Exception) as ei:
        _run(ext.extract([buf.getvalue()], model=MODEL_ID))
    assert "no text detected" in str(ei.value).lower()


def test_live_zero_disk_invariant(tmp_path, monkeypatch):
    # Private TMPDIR: shared /tmp has cross-process noise (desktop locks);
    # the invariant is that inference writes no temp files of its own.
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    assert os.listdir(tmp_path) == []
    _live_extract([_render_png(["zero disk invariant probe 12345"])])
    assert os.listdir(tmp_path) == []


def test_live_two_page_order_and_batch_api():
    """Scanned-PDF equivalent: 2 page-images → order preserved via API."""
    from fastapi.testclient import TestClient

    from ocr.api.app import create_ocr_app

    ext = _local_or_skip()
    config = {"base_url": "local", "model": MODEL_ID,
              "adapter": "paddleocr-local", "adapter_kind": "local",
              "supports_ocr_extraction": True, "verified": False}
    app = create_ocr_app(config=config, token="ocr-secret")
    app.state.extractor = ext
    # Rebuild engine around the warmed extractor (same model/capability).
    from ocr.api import service as ocr_service

    app.state.engine = ocr_service.build_engine(ext, config)
    client = TestClient(app)
    pages = [_render_png(["FIRST PAGE alpha beta gamma 111"]),
             _render_png(["SECOND PAGE delta epsilon zeta 222"])]
    docs = [{"doc_id": f"p{i+1}",
             "images_b64": [base64.b64encode(p).decode()]}
            for i, p in enumerate(pages)]
    headers = {"Authorization": "Bearer ocr-secret"}
    r = client.post("/v1/extract", json={"documents": docs}, headers=headers)
    assert r.status_code == 200, r.text
    by_id = {item["doc_id"]: item for item in r.json()["results"]}
    assert by_id["p1"]["status"] == "ok" and by_id["p2"]["status"] == "ok"
    t1 = by_id["p1"]["result"]["text"]
    t2 = by_id["p2"]["result"]["text"]
    assert "111" in t1 and "222" not in t1, t1
    assert "222" in t2 and "111" not in t2, t2
    assert by_id["p1"]["result"]["reading_order"] == [1]
    # readiness: warmed + confirmed → green, verified identity surfaced
    ready = client.get("/ready", headers=headers)
    assert ready.status_code == 200 and ready.json()["ready"] is True
    models = client.get("/v1/models", headers=headers).json()
    assert models[0]["verified"] is True
    assert models[0]["supports_ocr_extraction"] is True


def test_live_concurrency_smoke():
    ext = _local_or_skip()
    pages = [_render_png([f"concurrency page {i} number {1000+i}"]) for i in range(4)]

    async def _all():
        return await asyncio.gather(
            *[ext.extract([p], model=MODEL_ID) for p in pages])

    start = time.monotonic()
    results = _run(_all())
    elapsed = time.monotonic() - start
    print(f"\n[LIVE] concurrency 4x latency={elapsed:.2f}s")
    assert len(results) == 4 and all(r.text.strip() for r in results)
