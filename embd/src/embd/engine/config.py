"""Startup config for the model-agnostic embd service (env-only, validated).

Every field validates at startup; NOTHING silently falls back (a bad value
is ``InvalidConfigurationError`` → 422-style fail-closed boot, never a
quiet default swap that would mix embedding spaces).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from embd.core.exceptions import InvalidConfigurationError
from embd.engine.catalog import (
    CATALOG,
    DEFAULT_MODEL_ID,
    DEFAULT_REVISION,
    default_allowed_models,
    get_spec,
)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise InvalidConfigurationError(f"{name} must be a number, got {raw!r}")


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise InvalidConfigurationError(f"{name} must be an integer, got {raw!r}")


@dataclass(frozen=True)
class EmbdConfig:
    model_id: str = DEFAULT_MODEL_ID
    revision: str = DEFAULT_REVISION
    cache_dir: str = "/models"
    device: str = "cpu"          # auto -> cpu; only cpu is supported
    precision: str = "float32"   # float32 | bf16
    max_batch_size: int = 32
    max_concurrency: int = 2
    max_sequence_length: int | None = None  # None -> per-model default
    normalize: bool = True
    auto_download: bool = True
    auto_load: bool = True
    allowed_models: tuple[str, ...] = field(default_factory=default_allowed_models)
    hf_token: str | None = None
    query_prefix: str = ""       # operator override (bge retrieval setups)
    doc_prefix: str = ""
    min_free_gb: float = 5.0     # disk preflight floor for download/switch-fetch
    # Text-embedding routing: "auto" | "tei" | "st". TEI only ever serves
    # catalog models flagged tei_compatible; everything else stays on ST.
    tei_url: str = "http://tei:80"
    text_backend: str = "auto"


def _resolve_device(raw: str) -> str:
    want = (raw or "auto").strip().lower() or "auto"
    if want == "auto":
        return "cpu"
    if want == "cpu":
        return "cpu"
    # Explicit accelerator on a CPU-only box: fail closed, never silently CPU.
    raise InvalidConfigurationError(
        f"EMBD_DEVICE={raw!r} unsupported here: this build serves CPU only "
        "(use 'auto' or 'cpu')")


def load_config() -> EmbdConfig:
    """Read + validate env. Raises InvalidConfigurationError on any bad value."""
    model_id = _env("EMBD_MODEL_ID", DEFAULT_MODEL_ID) or DEFAULT_MODEL_ID
    spec = get_spec(model_id)
    if spec is None:
        raise InvalidConfigurationError(
            f"EMBD_MODEL_ID={model_id!r} is not in the verified catalog "
            f"({sorted(CATALOG)}); add it via catalog, never ad-hoc")
    revision = _env("EMBD_MODEL_REVISION", spec.revision) or spec.revision
    precision = (_env("EMBD_PRECISION", "float32") or "float32").lower()
    if precision in ("bfloat16", "bf16"):
        precision = "bf16"
    if precision not in ("float32", "bf16"):
        raise InvalidConfigurationError(
            f"EMBD_PRECISION={precision!r} invalid (expected float32|bf16)")
    max_batch = _env_int("EMBD_MAX_BATCH_SIZE", 32)
    if max_batch < 1:
        raise InvalidConfigurationError("EMBD_MAX_BATCH_SIZE must be >= 1")
    max_conc = _env_int("EMBD_MAX_CONCURRENCY", 2)
    if max_conc < 1:
        raise InvalidConfigurationError("EMBD_MAX_CONCURRENCY must be >= 1")
    max_seq_raw = _env("EMBD_MAX_SEQUENCE_LENGTH", "")
    max_seq: int | None = None
    if max_seq_raw:
        try:
            max_seq = int(max_seq_raw)
        except ValueError:
            raise InvalidConfigurationError(
                f"EMBD_MAX_SEQUENCE_LENGTH must be an integer, got {max_seq_raw!r}")
        if max_seq < 1:
            raise InvalidConfigurationError("EMBD_MAX_SEQUENCE_LENGTH must be >= 1")
    raw_allowed = _env("EMBD_ALLOWED_MODELS", "")
    if raw_allowed:
        allowed = tuple(m.strip() for m in raw_allowed.split(",") if m.strip())
        unknown = [m for m in allowed if m not in CATALOG]
        if unknown:
            raise InvalidConfigurationError(
                f"EMBD_ALLOWED_MODELS lists unknown models {unknown} "
                f"(catalog: {sorted(CATALOG)})")
        if model_id not in allowed:
            raise InvalidConfigurationError(
                f"EMBD_MODEL_ID={model_id!r} is not in EMBD_ALLOWED_MODELS")
        allowed_models = allowed
    else:
        allowed_models = default_allowed_models()
    hf_token = os.environ.get("HF_TOKEN", "").strip() or None
    cache_dir = _env("EMBD_MODEL_CACHE", "/models") or "/models"
    query_prefix = _env("EMBD_QUERY_PREFIX", "")
    doc_prefix = _env("EMBD_DOC_PREFIX", "")
    if len(query_prefix) > 256 or len(doc_prefix) > 256:
        raise InvalidConfigurationError(
            "EMBD_QUERY_PREFIX/EMBD_DOC_PREFIX must be <= 256 chars")
    if max_seq is not None:
        ctx = spec.context_length if spec else None
        if ctx is not None and max_seq > ctx:
            raise InvalidConfigurationError(
                f"EMBD_MAX_SEQUENCE_LENGTH={max_seq} exceeds model "
                f"context_length={ctx} for {model_id!r}")
    min_free_gb = _env_float("EMBD_MIN_FREE_GB", 5.0)
    if min_free_gb < 0:
        raise InvalidConfigurationError("EMBD_MIN_FREE_GB must be >= 0")
    tei_url = _env("EMBD_TEI_URL", "http://tei:80") or "http://tei:80"
    if not tei_url.startswith(("http://", "https://")):
        raise InvalidConfigurationError(
            f"EMBD_TEI_URL must be an http(s) URL, got {tei_url!r}")
    text_backend = (_env("EMBD_TEXT_BACKEND", "auto") or "auto").lower()
    if text_backend not in ("auto", "tei", "st"):
        raise InvalidConfigurationError(
            f"EMBD_TEXT_BACKEND={text_backend!r} invalid (expected auto|tei|st)")
    return EmbdConfig(
        model_id=model_id, revision=revision, cache_dir=cache_dir,
        device=_resolve_device(_env("EMBD_DEVICE", "auto")),
        precision=precision, max_batch_size=max_batch, max_concurrency=max_conc,
        max_sequence_length=max_seq,
        normalize=_env_bool("EMBD_NORMALIZE", True),
        auto_download=_env_bool("EMBD_AUTO_DOWNLOAD", True),
        auto_load=_env_bool("EMBD_AUTO_LOAD", True),
        allowed_models=allowed_models, hf_token=hf_token,
        query_prefix=query_prefix,
        doc_prefix=doc_prefix,
        min_free_gb=min_free_gb,
        tei_url=tei_url,
        text_backend=text_backend,
    )
