"""ModelManager: single-active-model lifecycle for the self-hosted service.

States: UNCONFIGURED -> CONFIGURED -> DOWNLOADING -> LOADING -> READY
(+ SWITCHING / UNLOADING / FAILED / DEGRADED). READY is set ONLY after a
live test inference returns finite vectors with dims > 0 — never on
weight-presence alone (RC-3: readiness was a full inference under a 3s
probe; now /ready reads this loaded flag, no inference inside the probe).

Switches are commit-or-keep: the new model downloads + loads + test-embeds
on the side; the active runtime swaps only on success, so a failed switch
preserves the previous active model (with a ``previous`` record for
operator rollback).
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from embd.core.exceptions import InvalidConfigurationError, ValidationError
from embd.engine import downloader
from embd.engine.catalog import (
    CATALOG,
    QWEN_MODEL_ID,
    TEXT_RUNTIME_IDS,
    get_spec,
)
from embd.engine.config import EmbdConfig
from embd.engine.types import (
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingKind,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)

LIFECYCLES = ("UNCONFIGURED", "CONFIGURED", "DOWNLOADING", "LOADING",
              "READY", "SWITCHING", "UNLOADING", "FAILED", "DEGRADED")

_TEST_INPUTS = ["manager readiness probe", "second probe input"]

# TEI sidecar identity (mirrors the hardcoded --model-id snapshot path in
# the docker-compose.yml `tei` service): TEI serves exactly this snapshot
# offline from the read-only cache mount. Text routed to TEI MUST match it —
# a same-dims foreign model/revision would otherwise serve silently wrong
# vectors (_check_dims pins width only, never identity).
TEI_PINNED_MODEL_ID = "BAAI/bge-small-en-v1.5"
TEI_PINNED_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"


def _normalize_model_id(model_id: str) -> str:
    """HF repo id for identity comparison (case/whitespace-insensitive)."""
    return model_id.strip().strip("/").lower()


def sanitize_error(exc: BaseException, limit: int = 300) -> str:
    """Last-error text safe for /v1/status: truncated + secret-redacted."""
    text = f"{type(exc).__name__}: {exc}"[:limit]
    text = re.sub(r"(?i)(token|secret|key|password|authorization)[=: ]+\S+",
                  r"\1=<redacted>", text)
    return text


@dataclass
class ActiveModel:
    model_id: str
    revision: str
    runtime_kind: str   # "st-text" | "qwen"
    dimensions: int
    context_length: int | None


def _host_total_ram_gb() -> float | None:
    """Host total RAM in GB (non-blocking estimate source, never raises)."""
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = float(line.split()[1])
                    return kb / (1024 ** 2)
    except (OSError, ValueError, IndexError):
        pass
    return None


def _memory_warning(model_id: str) -> str | None:
    """Non-blocking RAM estimate: warn when host RAM < spec.min_mem_gb."""
    spec = get_spec(model_id)
    if spec is None:
        return None
    total = _host_total_ram_gb()
    if total is None:
        return None
    if total < spec.min_mem_gb:
        return (f"host RAM {total:.1f}GB < estimated "
                f"{spec.min_mem_gb:g}GB for {model_id!r}; "
                f"expect slow load or OOM (CPU-only box)")
    return None


class ModelManager:
    def __init__(self, config: EmbdConfig) -> None:
        self._config = config
        self._lifecycle = "CONFIGURED"
        self._active: ActiveModel | None = None
        self._runtime: Any = None
        self._previous: dict | None = None
        self._last_error: str = ""
        self._loading = False
        self._started_at = time.monotonic()
        self._last_validate_ts: float | None = None
        self.requests_total = 0
        self.errors_total = 0
        self.last_latency_ms: float | None = None
        self._lock = asyncio.Lock()

    # --- introspection ----------------------------------------------------

    @property
    def lifecycle(self) -> str:
        return self._lifecycle

    @property
    def ready(self) -> bool:
        return self._lifecycle == "READY" and self._active is not None

    @property
    def active(self) -> ActiveModel | None:
        return self._active

    def _uptime_s(self) -> float:
        return time.monotonic() - self._started_at

    def status(self) -> dict:
        active = self._active
        serving_id = active.model_id if active else self._config.model_id
        serving_rev = active.revision if active else self._config.revision
        spec = get_spec(serving_id)
        return {
            "model_id": serving_id,
            "revision": serving_rev,
            "runtime": active.runtime_kind if active else "none",
            "device": self._config.device,
            "precision": self._config.precision,
            "lifecycle": self._lifecycle,
            "dimensions": active.dimensions if active else None,
            "capabilities": list(spec.capabilities) if spec else [],
            "context_length": (active.context_length if active and active.context_length
                               else (spec.context_length if spec else None)),
            "loading": self._loading,
            "last_error": self._last_error,
            "uptime_s": round(self._uptime_s(), 1),
            "requests_total": self.requests_total,
            "errors_total": self.errors_total,
            "last_latency_ms": self.last_latency_ms,
            "last_validate_ts": self._last_validate_ts,
            "cache": {
                "downloaded": downloader.is_downloaded(
                    self._config.cache_dir, serving_id, serving_rev),
                "bytes": downloader.cache_bytes(
                    self._config.cache_dir, serving_id, serving_rev),
            },
        }

    def catalog(self) -> list[dict]:
        out = []
        for spec in CATALOG.values():
            rev = (self._active.revision if self._active
                   and self._active.model_id == spec.model_id else spec.revision)
            live_dims = (self._active.dimensions if self._active
                             and self._active.model_id == spec.model_id else None)
            out.append({
                "model_id": spec.model_id, "revision": rev,
                "license": spec.license, "metric": spec.metric,
                "modalities": list(spec.modalities),
                "capabilities": list(spec.capabilities),
                "context_length": spec.context_length,
                "dimensions": live_dims,
                "dims": live_dims if live_dims is not None else spec.dimensions_hint,
                "dimensions_hint": spec.dimensions_hint,
                "downloaded": downloader.is_downloaded(
                    self._config.cache_dir, spec.model_id, rev),
                "active": bool(self._active
                               and self._active.model_id == spec.model_id),
                "gated": spec.gated,
                "min_mem_gb": spec.min_mem_gb,
            })
        return out

    def downloads(self) -> list[dict]:
        rows = []
        for spec in CATALOG.values():
            rev = (self._active.revision if self._active
                   and self._active.model_id == spec.model_id else spec.revision)
            rows.append({
                "model_id": spec.model_id, "revision": rev,
                "downloaded": downloader.is_downloaded(
                    self._config.cache_dir, spec.model_id, rev),
                "bytes": downloader.cache_bytes(
                    self._config.cache_dir, spec.model_id, rev),
            })
        return rows

    # --- lifecycle --------------------------------------------------------

    async def startup(self) -> None:
        """Boot path: download + load when configured (never crashes boot)."""
        async with self._lock:
            if self._config.auto_download:
                await self._ensure_downloaded_locked(self._config.model_id,
                                                     self._config.revision)
            if self._lifecycle == "FAILED":
                return
            if self._config.auto_load:
                await self._load_active(self._config.model_id, self._config.revision)

    async def _ensure_downloaded(self, model_id: str, revision: str) -> dict | None:
        async with self._lock:
            return await self._ensure_downloaded_locked(model_id, revision)

    async def _ensure_downloaded_locked(self, model_id: str, revision: str) -> dict | None:
        self._lifecycle = "DOWNLOADING"
        self._loading = True
        try:
            info = await asyncio.to_thread(
                downloader.ensure_model_cached,
                model_id, revision, self._config.cache_dir, self._config.hf_token)
            if self._lifecycle == "DOWNLOADING":
                self._lifecycle = "CONFIGURED"
            return info
        except Exception as exc:
            self._lifecycle = "FAILED"
            self._last_error = sanitize_error(exc)
            logger.warning("model download failed %s: %s", model_id, self._last_error)
            return None
        finally:
            self._loading = False

    def _build_runtime(self, model_id: str, revision: str, snapshot: str) -> Any:
        from embd.engine.runtime import QwenRuntime, STTextRuntime

        if self._config.text_backend == "tei":
            tei_spec = get_spec(model_id)
            if tei_spec is None or not tei_spec.tei_compatible:
                # Explicit tei never silently implies TEI everywhere: models
                # outside the BERT-compatible set keep their local runtime.
                logger.warning(
                    "EMBD_TEXT_BACKEND=tei has no TEI route for %s (TEI serves "
                    "text-only BERT-compatible models); using the local runtime",
                    model_id)
        if model_id == QWEN_MODEL_ID:
            return ("qwen", QwenRuntime(
                cache_dir=self._config.cache_dir, revision=revision,
                precision=self._config.precision))
        if model_id in TEXT_RUNTIME_IDS:
            spec = get_spec(model_id)
            tei = None
            if (spec is not None and spec.tei_compatible
                    and self._config.text_backend != "st"):
                if (_normalize_model_id(model_id)
                        != _normalize_model_id(TEI_PINNED_MODEL_ID)
                        or revision.strip() != TEI_PINNED_REVISION):
                    logger.error(
                        "TEI identity mismatch: configured %s@%s != TEI "
                        "sidecar %s@%s (compose `tei` --model-id); refusing "
                        "the TEI route (align EMBD_MODEL_ID/REVISION or set "
                        "EMBD_TEXT_BACKEND=st)",
                        model_id, revision,
                        TEI_PINNED_MODEL_ID, TEI_PINNED_REVISION)
                    raise InvalidConfigurationError(
                        f"configured model {model_id!r} diverges from the TEI "
                        f"sidecar snapshot ({TEI_PINNED_MODEL_ID!r}); refusing "
                        f"to serve via TEI (align EMBD_MODEL_ID/REVISION or "
                        f"set EMBD_TEXT_BACKEND=st)")
                from embd.engine.tei import TeiClient

                tei = TeiClient(self._config.tei_url)
            return ("st-text", STTextRuntime(
                snapshot, device=self._config.device,
                precision=self._config.precision,
                max_seq_length=self._config.max_sequence_length,
                max_batch_size=self._config.max_batch_size,
                max_concurrency=self._config.max_concurrency,
                query_prefix=self._config.query_prefix,
                doc_prefix=self._config.doc_prefix,
                tei=tei, tei_mode=self._config.text_backend))
        raise InvalidConfigurationError(
            f"no local runtime for model {model_id!r}")

    async def _load_active(self, model_id: str, revision: str) -> bool:
        """Load + test-inference; READY only on finite dims>0 vectors."""
        self._lifecycle = "LOADING"
        self._loading = True
        try:
            # Download step (respects auto_download; offline reuse otherwise).
            if self._config.auto_download:
                dl = await asyncio.to_thread(
                    downloader.ensure_model_cached, model_id, revision,
                    self._config.cache_dir, self._config.hf_token)
                snapshot = dl["snapshot"]
            else:
                snapshot = await asyncio.to_thread(
                    downloader.snapshot_path_for, self._config.cache_dir,
                    model_id, revision)
                if snapshot is None:
                    raise EmbeddingModelUnavailableError(
                        f"model {model_id!r} not cached and EMBD_AUTO_DOWNLOAD=false")
            kind, runtime = await asyncio.to_thread(
                self._build_runtime, model_id, revision, snapshot)
            if hasattr(runtime, "load"):
                await asyncio.to_thread(runtime.load)
            vecs = await runtime.embed(list(_TEST_INPUTS), kind="document")
            if (not vecs or not all(vecs) or len({len(v) for v in vecs}) != 1
                    or len(vecs[0]) < 1
                    or not all(math.isfinite(x) for v in vecs for x in v)):
                raise EmbeddingDimensionError(
                    f"test inference for {model_id!r} returned invalid vectors")
            dims = len(vecs[0])
            ctx = getattr(runtime, "context_length", None)
            if ctx is None:
                spec = get_spec(model_id)
                ctx = spec.context_length if spec else None
            self._runtime = runtime
            self._active = ActiveModel(model_id=model_id, revision=revision,
                                      runtime_kind=kind, dimensions=dims,
                                      context_length=ctx)
            self._lifecycle = "READY"
            self._last_validate_ts = time.time()
            self._last_error = ""
            logger.info("embd READY: %s dims=%d runtime=%s", model_id, dims, kind)
            return True
        except Exception as exc:
            if isinstance(exc, (EmbeddingError, InvalidConfigurationError,
                               ValidationError)):
                self._last_error = sanitize_error(exc)
            else:
                self._last_error = sanitize_error(normalize_embedding_error(exc))
            self._lifecycle = "FAILED"
            logger.warning("model load failed %s: %s", model_id, self._last_error)
            return False
        finally:
            self._loading = False

    # --- serving ----------------------------------------------------------

    def _check_model_param(self, model: str | None) -> None:
        if model is None or model == "":
            return
        if self._active and model in (self._active.model_id,):
            return
        # platform-default alias resolves to the ACTIVE model only
        # (prevents silent cross-space serving); anything else is 404 with
        # a hint naming the serving model + dims.
        if model == "platform-default" and self._active is not None:
            return
        hint = (f"{self._active.model_id} ({self._active.dimensions}d)"
                if self._active else "none serving")
        raise EmbeddingModelNotFoundError(
            f"embedding model {model!r} is not the active model "
            f"(serving {hint}); switch via POST /v1/admin/switch")

    def _require_ready(self) -> ActiveModel:
        if not self.ready or self._active is None or self._runtime is None:
            raise EmbeddingModelUnavailableError(
                f"embedding service not ready (lifecycle={self._lifecycle})"
                + (f": {self._last_error}" if self._last_error else ""))
        return self._active

    async def embed_texts(self, inputs: list[str], *,
                          kind: EmbeddingKind = "document",
                          model: str | None = None,
                          request_id: str | None = None) -> dict:
        from embd.engine.types import EmbeddingError

        start = time.monotonic()
        self._check_model_param(model)
        active = self._require_ready()
        if not inputs:
            raise EmbeddingError("no inputs to embed")
        if kind not in ("query", "document"):
            raise ValidationError(f"kind must be query|document, got {kind!r}")
        # Internal batching at MAX_BATCH_SIZE (RC-2: dead batching fix).
        out: list[list[float]] = []
        step = max(1, self._config.max_batch_size)
        try:
            for i in range(0, len(inputs), step):
                out.extend(await self._runtime.embed(inputs[i:i + step], kind=kind))
        except (EmbeddingError, ValidationError, InvalidConfigurationError):
            self.errors_total += 1
            raise
        except Exception as exc:
            self.errors_total += 1
            raise normalize_embedding_error(exc) from exc
        took_ms = (time.monotonic() - start) * 1000
        self.requests_total += 1
        self.last_latency_ms = round(took_ms, 1)
        logger.info("embed model=%s kind=%s n=%d dims=%d took_ms=%.1f req=%s",
                    active.model_id, kind, len(inputs), active.dimensions,
                    took_ms, request_id or "-")
        return {"model": active.model_id, "revision": active.revision,
                "dimensions": active.dimensions, "embeddings": out,
                "usage": {"input_texts": len(inputs)},
                "request_id": request_id or uuid.uuid4().hex[:12],
                "took_ms": round(took_ms, 1)}

    async def embed_images(self, images_b64: list[str], *,
                           instruction: str | None = None,
                           model: str | None = None) -> dict:
        from embd.engine.adapters import decode_image_b64

        if not images_b64:
            raise ValidationError("no images to embed")
        if instruction is not None and len(instruction) > 2000:
            raise ValidationError("instruction too long (limit 2000 chars)")
        # Decode BEFORE the readiness check: corrupt input is 422 even when
        # the service is unready (validation contract, never a 503 mask).
        images = [decode_image_b64(b) for b in images_b64]
        self._check_model_param(model)
        active = self._require_ready()
        spec = get_spec(active.model_id)
        if not spec or "image" not in spec.capabilities:
            from embd.engine.types import EmbeddingCapabilityError
            raise EmbeddingCapabilityError(
                f"active model {active.model_id!r} does not support image "
                f"embeddings (switch to a multimodal model)")
        start = time.monotonic()
        try:
            vecs = await self._runtime.embed_images(images, instruction=instruction)
        except (EmbeddingError, ValidationError, InvalidConfigurationError):
            self.errors_total += 1
            raise
        except Exception as exc:
            self.errors_total += 1
            raise normalize_embedding_error(exc) from exc
        took_ms = (time.monotonic() - start) * 1000
        self.requests_total += 1
        self.last_latency_ms = round(took_ms, 1)
        logger.info("embed-image model=%s n=%d dims=%d took_ms=%.1f",
                    active.model_id, len(images), active.dimensions, took_ms)
        return {"model": active.model_id, "revision": active.revision,
                "dimensions": active.dimensions, "embeddings": vecs,
                "took_ms": round(took_ms, 1)}

    # --- admin ------------------------------------------------------------

    def _check_allowlist(self, model_id: str) -> None:
        if model_id not in CATALOG:
            raise EmbeddingModelNotFoundError(
                f"embedding model {model_id!r} is not in the verified catalog")
        if model_id not in self._config.allowed_models:
            raise ValidationError(
                f"model {model_id!r} is outside EMBD_ALLOWED_MODELS "
                f"({list(self._config.allowed_models)})")

    async def admin_download(self, model_id: str,
                             revision: str | None = None) -> dict:
        async with self._lock:
            self._check_allowlist(model_id)
            spec = get_spec(model_id)
            assert spec is not None
            rev = revision or spec.revision
            try:
                downloader.check_free_space(
                    self._config.cache_dir, self._config.min_free_gb)
            except RuntimeError as exc:
                raise ValidationError(str(exc)) from exc
            prev_lifecycle = self._lifecycle
            if not self.ready:
                self._lifecycle = "DOWNLOADING"
                self._loading = True
            try:
                info = await asyncio.to_thread(
                    downloader.ensure_model_cached, model_id, rev,
                    self._config.cache_dir, self._config.hf_token)
                logger.info("admin download model=%s rev=%s bytes=%d",
                            model_id, rev[:12], info["bytes"])
                return {"model_id": model_id, "revision": rev,
                        "downloaded": True, "bytes": info["bytes"],
                        "snapshot": info["snapshot"]}
            finally:
                if not self.ready and self._lifecycle == "DOWNLOADING":
                    self._lifecycle = prev_lifecycle
                    self._loading = False

    async def admin_switch(self, model_id: str,
                           revision: str | None = None) -> dict:
        """Download -> load -> test-inference -> commit; failure keeps active."""
        async with self._lock:
            self._check_allowlist(model_id)
            spec = get_spec(model_id)
            assert spec is not None
            rev = revision or spec.revision
            try:
                downloader.check_free_space(
                    self._config.cache_dir, self._config.min_free_gb)
            except RuntimeError as exc:
                raise ValidationError(str(exc)) from exc
            prev_lifecycle = self._lifecycle
            self._lifecycle = "SWITCHING"
            self._loading = True
            try:
                await asyncio.to_thread(
                    downloader.ensure_model_cached, model_id, rev,
                    self._config.cache_dir, self._config.hf_token)
                snapshot = await asyncio.to_thread(
                    downloader.snapshot_path_for, self._config.cache_dir,
                    model_id, rev)
                if snapshot is None:
                    raise EmbeddingModelUnavailableError(
                        f"model {model_id!r} not cached after download")
                kind, runtime = await asyncio.to_thread(
                    self._build_runtime, model_id, rev, snapshot)
                if hasattr(runtime, "load"):
                    await asyncio.to_thread(runtime.load)
                vecs = await runtime.embed(list(_TEST_INPUTS), kind="document")
                if (not vecs or len({len(v) for v in vecs}) != 1
                        or len(vecs[0]) < 1
                        or not all(math.isfinite(x) for v in vecs for x in v)):
                    raise EmbeddingDimensionError(
                        f"test inference for {model_id!r} returned invalid vectors")
                if self._active is not None:
                    self._previous = {"model_id": self._active.model_id,
                                      "revision": self._active.revision}
                ctx = getattr(runtime, "context_length", None) or spec.context_length
                self._runtime = runtime
                self._active = ActiveModel(
                    model_id=model_id, revision=rev, runtime_kind=kind,
                    dimensions=len(vecs[0]), context_length=ctx)
                self._lifecycle = "READY"
                self._last_validate_ts = time.time()
                self._last_error = ""
                logger.info("embd SWITCHED: %s dims=%d (prev=%s)",
                            model_id, len(vecs[0]), self._previous)
                return {"model_id": model_id, "revision": rev,
                        "lifecycle": "READY", "dimensions": len(vecs[0]),
                        "previous": self._previous,
                        "memory_warning": _memory_warning(model_id)}
            except (ValidationError, EmbeddingModelNotFoundError):
                raise
            except Exception as exc:
                err = (exc if isinstance(
                    exc, (EmbeddingError, InvalidConfigurationError))
                    else normalize_embedding_error(exc))
                self._last_error = sanitize_error(err)
                # Commit-or-keep: restore previous lifecycle, active untouched.
                self._lifecycle = (prev_lifecycle if prev_lifecycle in
                                   ("READY", "FAILED", "CONFIGURED") else "FAILED")
                logger.warning("embd switch FAILED (kept %s): %s",
                               self._active.model_id if self._active else "none",
                               self._last_error)
                from embd.engine.types import EmbeddingError as _EE
                if isinstance(err, _EE):
                    raise err
                raise EmbeddingModelUnavailableError(self._last_error) from err
            finally:
                self._loading = False

    async def admin_benchmark(self, texts: list[str]) -> dict:
        active = self._require_ready()
        if not texts:
            raise ValidationError("no texts to benchmark")
        t0 = time.monotonic()
        single = await self._runtime.embed([texts[0]], kind="document")
        single_ms = (time.monotonic() - t0) * 1000
        t1 = time.monotonic()
        vecs = await self._runtime.embed(list(texts), kind="document")
        batch_ms = (time.monotonic() - t1) * 1000
        return {"model": active.model_id, "revision": active.revision,
                "device": self._config.device,
                "precision": self._config.precision,
                "n": len(texts), "dims": len(vecs[0]),
                "single_ms": round(single_ms, 1),
                "batch_ms": round(batch_ms, 1),
                "per_input_ms": round(batch_ms / max(1, len(texts)), 1)}
