"""Inference runtimes behind the model manager (local, CPU-only).

- ``STTextRuntime``: sentence-transformers for the text catalog models
  (bge-small, embeddinggemma, minilm). Query-vs-document routing prefers the
  checkpoint's ``encode_query``/``encode_document`` when present, else plain
  ``encode`` with the operator prefixes. Vectors are L2-normalized
  SERVICE-side (always), dims come from live output, every vector is
  finite-checked.
- ``QwenRuntime``: thin WRAP around the existing
  ``LocalQwen3VLEmbeddingAdapter`` (text + image joint space) — not rewritten.
"""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

from embd.engine.types import EmbeddingKind, l2_normalize

logger = logging.getLogger(__name__)


def _finite_ok(vecs: list[list[float]]) -> bool:
    return all(math.isfinite(x) for v in vecs for x in v)


class STTextRuntime:
    """sentence-transformers text runtime (CPU, semaphore-bounded)."""

    def __init__(self, snapshot: str, *, device: str = "cpu",
                 precision: str = "float32", max_seq_length: int | None = None,
                 max_batch_size: int = 32, max_concurrency: int = 2,
                 query_prefix: str = "", doc_prefix: str = "",
                 tei: Any = None, tei_mode: str = "auto") -> None:
        self._snapshot = snapshot
        self._device = device
        self._precision = precision
        self._max_seq_length = max_seq_length
        self._max_batch_size = max_batch_size
        self._query_prefix = query_prefix
        self._doc_prefix = doc_prefix
        self._model: Any = None
        self._sem = asyncio.Semaphore(max_concurrency)
        self.context_length: int | None = None
        # Optional TEI sidecar (text-only): _tei_auto caches the "auto" health
        # verdict once per process; _dims pins the served vector width across
        # BOTH paths (TEI and ST) so embedding spaces can never be mixed.
        self._tei = tei
        self._tei_mode = tei_mode
        self._tei_auto: bool | None = None
        self._dims: int | None = None

    def load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            from embd.engine.types import EmbeddingModelUnavailableError
            raise EmbeddingModelUnavailableError(
                f"text embedding runtime missing: install torch + "
                f"sentence-transformers ({exc})") from exc
        dtype = torch.bfloat16 if self._precision == "bf16" else torch.float32
        # Plain ST checkpoints (bge/minilm/gemma) load WITHOUT remote code;
        # trust_remote_code=True is reserved for the Qwen adapter below.
        try:
            self._model = SentenceTransformer(
                self._snapshot, trust_remote_code=False, device=self._device,
                model_kwargs={"dtype": dtype})
        except Exception as exc:
            from embd.engine.types import normalize_embedding_error
            raise normalize_embedding_error(exc) from exc
        if self._max_seq_length:
            try:
                self._model.max_seq_length = self._max_seq_length
            except Exception as exc:
                logger.warning("ignoring max_seq_length override: %s", exc)
        try:
            self.context_length = int(self._model.max_seq_length)
        except Exception:
            self.context_length = None

    def _encode_call(self, texts: list[str], kind: EmbeddingKind) -> Any:
        assert self._model is not None
        encode = self._model.encode
        if kind == "query" and hasattr(self._model, "encode_query"):
            return self._model.encode_query(
                texts, batch_size=self._max_batch_size,
                normalize_embeddings=False, convert_to_numpy=True,
                show_progress_bar=False)
        if kind == "document" and hasattr(self._model, "encode_document"):
            return self._model.encode_document(
                texts, batch_size=self._max_batch_size,
                normalize_embeddings=False, convert_to_numpy=True,
                show_progress_bar=False)
        prefix = self._query_prefix if kind == "query" else self._doc_prefix
        if prefix:
            texts = [t if t.startswith(prefix) else f"{prefix}{t}" for t in texts]
        return encode(texts, batch_size=self._max_batch_size,
                      normalize_embeddings=False, convert_to_numpy=True,
                      show_progress_bar=False)

    def _check_dims(self, dims: int, source: str) -> None:
        """Pin the first served width; any later mismatch is a hard error."""
        from embd.engine.types import EmbeddingDimensionError

        if self._dims is None:
            self._dims = dims
        elif dims != self._dims:
            raise EmbeddingDimensionError(
                f"{source} dimension mismatch: {dims} != {self._dims} "
                "(refusing to mix embedding spaces)")

    async def _tei_available(self) -> bool:
        if self._tei_mode == "st":
            return False
        if self._tei_mode == "tei":
            return True
        if self._tei_auto is None:  # probe once; sticky until a failure/restart
            self._tei_auto = await self._tei.health()
        return self._tei_auto

    async def _tei_embed(self, texts: list[str],
                         kind: EmbeddingKind) -> list[list[float]]:
        from embd.engine.types import (
            EmbeddingDimensionError,
            EmbeddingModelUnavailableError,
        )

        # TEI has no query/document mode: kind is accepted and ignored for
        # TEI-served models (measured cosine 1.0 parity with the ST path on
        # BAAI/bge-small-en-v1.5: same CLS pooling + L2 normalization).
        # Operator prefixes are applied here exactly like the ST fallback.
        prefix = self._query_prefix if kind == "query" else self._doc_prefix
        prepared = ([t if t.startswith(prefix) else f"{prefix}{t}" for t in texts]
                    if prefix else list(texts))
        vecs = await self._tei.embed(prepared)
        if (len(vecs) != len(texts) or not vecs
                or any(len(r) != len(vecs[0]) or not r for r in vecs)):
            raise EmbeddingModelUnavailableError("TEI returned malformed output")
        if not _finite_ok(vecs):
            raise EmbeddingDimensionError("TEI returned non-finite values")
        self._check_dims(len(vecs[0]), "TEI")
        return [l2_normalize(v) for v in vecs]

    async def embed(self, texts: list[str],
                    kind: EmbeddingKind = "document") -> list[list[float]]:
        from embd.engine.types import (
            EmbeddingDimensionError,
            EmbeddingError,
            EmbeddingModelUnavailableError,
            normalize_embedding_error,
        )

        if not texts:
            raise EmbeddingError("no inputs to embed")
        # TEI routing is text-only and never changes API behavior for
        # empty-string inputs (ST keeps handling those). The same concurrency
        # semaphore bounds TEI and ST calls.
        if (self._tei is not None and all(texts)
                and await self._tei_available()):
            try:
                async with self._sem:
                    return await self._tei_embed(list(texts), kind)
            except EmbeddingDimensionError:
                raise
            except Exception as exc:
                err = normalize_embedding_error(exc)
                if (self._tei_mode == "auto"
                        and isinstance(err, EmbeddingModelUnavailableError)):
                    # Availability/transport only (connect/timeout/5xx/
                    # unreachable): degrade to ST once, then stay there
                    # (restart retries). Request rejections (4xx) and bad
                    # input never disable TEI: they surface the same
                    # taxonomy as the ST path.
                    self._tei_auto = False
                    logger.warning(
                        "TEI unavailable (%s); falling back to ST", err)
                else:
                    raise err from exc
        if self._model is None:
            await asyncio.to_thread(self.load)
        async with self._sem:
            try:
                raw = await asyncio.to_thread(self._encode_call, list(texts), kind)
            except EmbeddingError:
                raise
            except Exception as exc:
                raise normalize_embedding_error(exc) from exc
        vecs = [[float(x) for x in row] for row in raw]
        if not vecs or any(len(r) != len(vecs[0]) or not r for r in vecs):
            from embd.engine.types import EmbeddingModelUnavailableError
            raise EmbeddingModelUnavailableError(
                "text model returned malformed output")
        if not _finite_ok(vecs):
            raise EmbeddingDimensionError("text model returned non-finite values")
        self._check_dims(len(vecs[0]), "text model")
        # ALWAYS L2-normalize service-side (single scoring contract).
        return [l2_normalize(v) for v in vecs]

    def unload(self) -> None:
        self._model = None


class QwenRuntime:
    """Wrap the existing local Qwen adapter (text + image joint space)."""

    def __init__(self, *, cache_dir: str, revision: str,
                 precision: str = "bf16") -> None:
        from embd.engine.adapters import LocalQwen3VLEmbeddingAdapter

        dtype = "bfloat16" if precision == "bf16" else "float32"
        self._adapter = LocalQwen3VLEmbeddingAdapter(
            cache_dir=cache_dir, revision=revision, dtype=dtype)

    async def embed(self, texts: list[str],
                    kind: EmbeddingKind = "document") -> list[list[float]]:
        # NOTE: the Qwen ST checkpoint applies its default instruction
        # internally; kind routing is a no-op here (joint space, no prefixes).
        return await self._adapter.embed(texts, model="qwen", kind=kind)

    async def embed_images(self, images: list,
                           instruction: str | None = None) -> list[list[float]]:
        return await self._adapter.embed_images(
            images, model="qwen", instruction=instruction)
