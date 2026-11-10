"""Local embedding adapters (in-process inference only).

Interface (every adapter implements all of it):
- ``metadata`` — adapter identity + declared flavor capabilities.
- ``embed`` — one batch of vectors (query/document mode aware).
- ``health`` — live probe, never raises.
- errors normalized via ``normalize_embedding_error``.

Only the local Qwen3-VL adapter lives here (wrapped by QwenRuntime for the
multimodal catalog entry). Third-party embedding is served by explicit
backend provider adapters, never by this service.
"""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from embd.engine.types import (
    EmbeddingKind,
    EmbeddingModality,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AdapterMetadata:
    name: str
    endpoint: str
    supports_text_embeddings: bool = True
    supports_multimodal_embeddings: bool = False


@dataclass(frozen=True)
class AdapterHealth:
    ok: bool
    latency_ms: float
    detail: str = ""


class EmbeddingAdapter(ABC):
    """Common provider interface. ``embed`` raises normalized EmbeddingError."""

    metadata: AdapterMetadata

    @abstractmethod
    async def embed(
        self, inputs: list[str], *, model: str, kind: EmbeddingKind = "document",
    ) -> list[list[float]]:
        """Vectors for each input, order-preserved. Unsupported flavors raise."""

    async def embed_batch(
        self, inputs: list[str], *, model: str, kind: EmbeddingKind = "document",
        max_batch: int = 128,
    ) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(inputs), max_batch):
            out.extend(await self.embed(inputs[i:i + max_batch], model=model, kind=kind))
        return out

    @abstractmethod
    async def health(self) -> AdapterHealth:
        """Liveness probe. Never raises; ``ok=False`` carries the detail."""

    def require_flavor(self, modality: EmbeddingModality) -> None:
        from embd.engine.types import EmbeddingCapabilityError

        supported = (
            self.metadata.supports_multimodal_embeddings
            if modality == "multimodal" else self.metadata.supports_text_embeddings
        )
        if not supported:
            raise EmbeddingCapabilityError(
                f"adapter {self.metadata.name} does not support {modality} embeddings"
            )

    async def embed_images(
        self, images: list, *, model: str,
        instruction: str | None = None,
    ) -> list[list[float]]:
        """Joint-space image embeddings. Base default rejects (422) — only
        adapters whose deployment documents shared text/image space override."""
        from embd.engine.types import EmbeddingCapabilityError

        raise EmbeddingCapabilityError(
            f"adapter {self.metadata.name} does not support image embeddings"
        )


# --- local in-process adapter: Qwen3-VL-Embedding-2B (default path) ----------

#: Pinned Hugging Face repo + revision (verified 2026-11-10 via Hub API:
#: ``sha`` == this revision, license apache-2.0, ``library_name:
#: sentence-transformers``).
LOCAL_MODEL_ID = "Qwen/Qwen3-VL-Embedding-2B"
LOCAL_MODEL_REVISION = "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda"
LOCAL_MODEL_LICENSE = "Apache-2.0"
#: Native output dims (MRL 64-2048; we serve native 2048, no truncation).
LOCAL_NATIVE_DIMS = 2048
#: Default instruction (also the model's bundled ST default prompt).
LOCAL_DEFAULT_INSTRUCTION = "Represent the user's input."
#: Largest single image accepted by /v1/embed-image (10MB post-decode).
MAX_IMAGE_BYTES = 10 * 1024 * 1024
#: Marker written next to a verified cache dir (repo+revision+safetensors size).
CACHE_MARKER_NAME = ".embd-qwen3-vl-2b.ready"


def _local_env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip() or default


def local_cache_dir() -> str:
    """Persistent weight cache. ``/models`` is the compose volume mount."""
    return _local_env("EMBD_MODEL_CACHE", "/models")


def local_revision() -> str:
    return _local_env("EMBD_MODEL_REVISION", LOCAL_MODEL_REVISION)


def local_dtype() -> str:
    """Compute dtype for CPU inference. ``bfloat16`` halves the 2B weight
    footprint (~4.3GB vs ~8.6GB float32); override with float32 if a host
    shows bf16 CPU numerics problems."""
    return _local_env("EMBD_MODEL_DTYPE", "bfloat16").lower()


def point_hf_home_at_cache(cache_dir: str) -> str:
    """Default HF/ST caches into the persistent volume (no re-download when
    the volume survives restarts). Explicit operator env wins."""
    os.environ.setdefault("HF_HOME", cache_dir)
    os.environ.setdefault("HF_HUB_CACHE", os.path.join(cache_dir, "hub"))
    os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", cache_dir)
    return cache_dir


def snapshot_path_for(cache_dir: str, revision: str) -> str | None:
    """Checked-out snapshot dir for the pinned revision, if present."""
    base = os.path.join(
        cache_dir, "hub",
        "models--Qwen--Qwen3-VL-Embedding-2B", "snapshots", revision,
    )
    if os.path.isdir(base) and os.path.exists(
            os.path.join(base, "model.safetensors")):
        return base
    return None


def read_cache_marker(cache_dir: str) -> dict | None:
    import json as _json

    try:
        with open(os.path.join(cache_dir, CACHE_MARKER_NAME)) as fh:
            data = _json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def cache_ready_for(cache_dir: str, revision: str) -> bool:
    """True only when the marker AND the pinned-revision weights agree."""
    marker = read_cache_marker(cache_dir)
    return bool(
        marker and marker.get("revision") == revision
        and marker.get("repo") == LOCAL_MODEL_ID
        and snapshot_path_for(cache_dir, revision) is not None
    )


def ensure_model_cached(cache_dir: str | None = None,
                        revision: str | None = None) -> str:
    """Download (first run only) + verify the pinned weights, write marker.

    Idempotent: when the marker + revision weights already exist, no network
    is touched. Returns the snapshot dir. Raises on any failure (fail-closed,
    never a partial cache presented as ready).
    """
    import json as _json

    from huggingface_hub import snapshot_download

    cache = cache_dir or local_cache_dir()
    rev = revision or local_revision()
    point_hf_home_at_cache(cache)
    if cache_ready_for(cache, rev):
        found = snapshot_path_for(cache, rev)
        assert found is not None
        return found
    snap = snapshot_download(repo_id=LOCAL_MODEL_ID, revision=rev,
                             cache_dir=os.path.join(cache, "hub"))
    weights = os.path.join(snap, "model.safetensors")
    if not os.path.exists(weights):
        raise RuntimeError(f"snapshot for {rev!r} lacks model.safetensors")
    marker = {"repo": LOCAL_MODEL_ID, "revision": rev,
              "safetensors_bytes": os.path.getsize(weights),
              "snapshot": snap}
    tmp = os.path.join(cache, CACHE_MARKER_NAME + ".tmp")
    with open(tmp, "w") as fh:
        _json.dump(marker, fh)
    os.replace(tmp, os.path.join(cache, CACHE_MARKER_NAME))
    logger.info("embd model cached: %s (%d bytes)", snap,
                marker["safetensors_bytes"])
    return snap


_LOCAL_LOCK = __import__("threading").Lock()
_LOCAL_INSTANCES: dict[tuple[str, str, str], "LocalQwen3VLEmbeddingAdapter"] = {}


def decode_image_b64(data_b64: str) -> "Image.Image":
    """Base64 → RGB Pillow image. Corrupt/oversized input raises
    ``ValidationError`` (422), never a 5xx."""
    import base64 as _b64
    import binascii as _binascii

    from embd.core.exceptions import ValidationError

    try:
        raw = _b64.b64decode(data_b64, validate=True)
    except (_binascii.Error, ValueError) as exc:
        raise ValidationError(f"invalid base64 image: {exc}") from exc
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValidationError(
            f"image too large: {len(raw)} bytes (limit {MAX_IMAGE_BYTES})")
    if not raw:
        raise ValidationError("empty image payload")
    try:
        from PIL import Image as _Image

        img = _Image.open(__import__("io").BytesIO(raw))
        img.load()  # force decode: catches truncated/corrupt files here
        return img.convert("RGB")
    except Exception as exc:
        raise ValidationError(f"undecodable image bytes: {exc}") from exc


class LocalQwen3VLEmbeddingAdapter(EmbeddingAdapter):
    """In-process Qwen3-VL-Embedding-2B via sentence-transformers (CPU).

    - Weights load once per process (lock-guarded singleton per
      ``(cache_dir, revision, dtype)``); ``HF_HOME``/``ST_HOME`` default
      into ``EMBD_MODEL_CACHE`` so a populated volume is reused.
    - ``health()`` is ``ok=True`` ONLY after a real warmup ``encode``
      succeeds — never on weight-presence alone.
    - Any load/inference failure raises fail-closed
      (``EmbeddingModelUnavailableError``); this adapter never fabricates
      vectors and makes no network calls on the inference path
      (snapshot dir is passed to ST directly).
    """

    metadata = AdapterMetadata(
        name="local", endpoint="in-process",
        supports_text_embeddings=True, supports_multimodal_embeddings=True,
    )

    def __init__(
        self,
        cache_dir: str | None = None,
        revision: str | None = None,
        dtype: str | None = None,
        instruction: str | None = None,
        encode_batch_size: int = 8,
    ) -> None:
        self._cache_dir = cache_dir or local_cache_dir()
        self._revision = revision or local_revision()
        self._dtype = (dtype or local_dtype()).lower()
        self._instruction = instruction or LOCAL_DEFAULT_INSTRUCTION
        self._encode_batch_size = encode_batch_size
        self._model: Any = None
        self._warmed_up = False
        self.metadata = AdapterMetadata(
            name="local", endpoint="in-process",
            supports_text_embeddings=True, supports_multimodal_embeddings=True,
        )

    @classmethod
    def shared(cls, cache_dir: str | None = None,
               revision: str | None = None,
               dtype: str | None = None) -> "LocalQwen3VLEmbeddingAdapter":
        """Process-wide singleton (one 2B weight copy per config)."""
        cache = cache_dir or local_cache_dir()
        rev = revision or local_revision()
        dt = (dtype or local_dtype()).lower()
        key = (cache, rev, dt)
        with _LOCAL_LOCK:
            inst = _LOCAL_INSTANCES.get(key)
            if inst is None:
                inst = cls(cache_dir=cache, revision=rev, dtype=dt)
                _LOCAL_INSTANCES[key] = inst
            return inst

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        with _LOCAL_LOCK:
            if self._model is not None:
                return self._model
            try:
                import torch
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise EmbeddingModelUnavailableError(
                    "local embedding runtime missing: install torch + "
                    f"sentence-transformers ({exc})") from exc
            try:
                snap = ensure_model_cached(self._cache_dir, self._revision)
            except Exception as exc:
                # Missing cache, offline, download failure: the model is
                # UNAVAILABLE (503), never a generic 502. Never fake vectors.
                raise EmbeddingModelUnavailableError(
                    f"local model weights unavailable: {exc}") from exc
            try:
                torch_dtype = (torch.bfloat16 if self._dtype == "bfloat16"
                               else torch.float32)
                self._model = SentenceTransformer(
                    snap, trust_remote_code=True, device="cpu",
                    model_kwargs={"dtype": torch_dtype},
                )
            except Exception as exc:
                if "out of memory" in str(exc).lower():
                    raise EmbeddingModelUnavailableError(
                        f"local model out of memory: {exc}") from exc
                raise normalize_embedding_error(exc) from exc
            return self._model

    def _encode(self, inputs: list) -> list[list[float]]:
        import asyncio as _asyncio

        model = self._load_model()
        try:
            vecs = model.encode(
                inputs, prompt=self._instruction, batch_size=self._encode_batch_size,
                normalize_embeddings=True, convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            raise normalize_embedding_error(exc) from exc
        out = [[float(x) for x in row] for row in vecs]
        if len(out) != len(inputs) or any(len(r) != LOCAL_NATIVE_DIMS for r in out):
            from embd.engine.types import EmbeddingDimensionError
            raise EmbeddingDimensionError(
                f"local model returned unexpected shape for {len(inputs)} inputs")
        self._warmed_up = True  # real inference succeeded (not just weights)
        return out

    async def _warmup(self) -> None:
        import asyncio as _asyncio

        if self._warmed_up:
            return
        await _asyncio.to_thread(self._encode, ["warmup probe"])

    async def embed(self, inputs: list[str], *, model: str,
                    kind: EmbeddingKind = "document") -> list[list[float]]:
        import asyncio as _asyncio

        if not inputs:
            from embd.engine.types import EmbeddingError
            raise EmbeddingError("no inputs to embed")
        try:
            return await _asyncio.to_thread(self._encode, list(inputs))
        except Exception as exc:
            from embd.engine.types import EmbeddingError
            if isinstance(exc, EmbeddingError):
                raise
            logger.warning("local embedding inference failed: %s", exc)
            raise normalize_embedding_error(exc) from exc

    async def embed_images(
        self, images: list, *, model: str,
        instruction: str | None = None,
    ) -> list[list[float]]:
        """Joint-space embeddings for PIL images (same 2048-d normed space).

        Base-class implementations reject this (422 capability error); the
        local model natively shares the text/image space.
        """
        import asyncio as _asyncio

        if not images:
            from embd.engine.types import EmbeddingError
            raise EmbeddingError("no images to embed")
        prompt = instruction or self._instruction
        payloads = [{"image": img} for img in images]
        try:
            import asyncio as _aio

            def _run() -> list[list[float]]:
                st_model = self._load_model()
                try:
                    vecs = st_model.encode(
                        payloads, prompt=prompt,
                        batch_size=self._encode_batch_size,
                        normalize_embeddings=True, convert_to_numpy=True,
                        show_progress_bar=False,
                    )
                except Exception as exc:
                    raise normalize_embedding_error(exc) from exc
                out = [[float(x) for x in row] for row in vecs]
                if len(out) != len(images) or any(
                        len(r) != LOCAL_NATIVE_DIMS for r in out):
                    from embd.engine.types import EmbeddingDimensionError
                    raise EmbeddingDimensionError(
                        "local model returned unexpected image-embedding shape")
                self._warmed_up = True
                return out

            return await _aio.to_thread(_run)
        except Exception as exc:
            from embd.engine.types import EmbeddingError
            if isinstance(exc, EmbeddingError):
                raise
            logger.warning("local image embedding inference failed: %s", exc)
            raise normalize_embedding_error(exc) from exc

    async def health(self) -> AdapterHealth:
        start = time.monotonic()
        try:
            await self._warmup()
            return AdapterHealth(ok=self._warmed_up,
                                 latency_ms=(time.monotonic() - start) * 1000)
        except Exception as exc:
            return AdapterHealth(ok=False,
                                 latency_ms=(time.monotonic() - start) * 1000,
                                 detail=str(exc)[:200])
