"""Model weight downloader: one cached snapshot per (model_id, revision).

Layout reuses the HF hub cache (``<cache>/hub``) so the existing 4GB Qwen
volume is kept as-is; a per-model marker records the verified download and
prevents re-downloads. Partial/failed downloads never read as ready (marker
is written atomically only after weight verification).
"""

from __future__ import annotations

import json
import logging
import os
import threading

from embd.engine.catalog import QWEN_MODEL_ID

logger = logging.getLogger(__name__)

#: Legacy Qwen marker (pre-refactor name) — still honored read-only so the
#: existing populated volume is reused without re-download.
LEGACY_QWEN_MARKER = ".embd-qwen3-vl-2b.ready"
LEGACY_QWEN_REPO = "Qwen/Qwen3-VL-Embedding-2B"

def _contained(cache_dir: str, *parts: str) -> str:
    """Join + abspath-guard: rejects ``..``/absolute escapes (fail closed)."""
    base = os.path.abspath(cache_dir)
    path = os.path.abspath(os.path.join(cache_dir, *parts))
    if path != base and not path.startswith(base + os.sep):
        raise ValueError(f"path escapes cache dir: {path!r}")
    return path


_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin",
                 "model.safetensors.index.json")

#: Torch-serve file scope: the CPU sentence-transformers runtime needs configs,
#: tokenizers and torch weights only. TF/Flax/Rust/ONNX/msgpack artifacts are
#: excluded so a snapshot pull stays proportional to the served model (a full
#: snapshot of minilm is multi-GB of unused frameworks). Exclusion is LOUD, not
#: silent: verification below fails closed when the torch weights are absent.
_ALLOW_PATTERNS = ("*.json", "*.txt", "*.model", "tokenizer*",
                   "*.safetensors", "pytorch_model.bin", "*.md", "*.py")
#: Framework artifacts never executed by the torch CPU runtime. (The repo for
#: minilm bundles ~2.5GB of ONNX/OpenVINO quants; TF/Flax/Rust similar.)
_IGNORE_PATTERNS = ("*.onnx", "*.h5", "*.ot", "*.msgpack", "*.onnx_data",
                    "onnx/*", "openvino/*")

_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(model_id: str, revision: str) -> threading.Lock:
    key = (model_id, revision)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _locks[key] = lock
        return lock


def marker_name(model_id: str, revision: str) -> str:
    if (".." in revision or "/" in revision or chr(92) in revision
            or revision.startswith((".", "/"))):
        raise ValueError(f"invalid revision: {revision!r}")
    slug = model_id.replace("/", "_")
    if ".." in slug or "/" in slug or chr(92) in slug:
        raise ValueError(f"invalid model_id: {model_id!r}")
    return f".embd-{slug}@{revision}.ready"


def read_marker(cache_dir: str, model_id: str, revision: str) -> dict | None:
    for name in (marker_name(model_id, revision),
                 LEGACY_QWEN_MARKER if model_id == QWEN_MODEL_ID else ""):
        if not name:
            continue
        try:
            with open(_contained(cache_dir, name)) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("revision") == revision and (
                data.get("repo") == model_id or data.get("repo") == LEGACY_QWEN_REPO
                and model_id == QWEN_MODEL_ID):
            return data
    return None


def snapshot_path_for(cache_dir: str, model_id: str, revision: str) -> str | None:
    base = _contained(cache_dir, "hub",
                        "models--" + model_id.replace("/", "--"),
                        "snapshots", revision)
    if os.path.isdir(base) and any(
            os.path.exists(os.path.join(base, f)) for f in _WEIGHT_FILES):
        return base
    return None


def cache_bytes(cache_dir: str, model_id: str, revision: str) -> int:
    """Best-effort on-disk bytes for status reporting (never raises)."""
    try:
        snap = snapshot_path_for(cache_dir, model_id, revision)
        if snap is None:
            return 0
        total = 0
        for root, _, files in os.walk(snap):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total
    except Exception:
        return 0


def is_downloaded(cache_dir: str, model_id: str, revision: str) -> bool:
    return (read_marker(cache_dir, model_id, revision) is not None
            and snapshot_path_for(cache_dir, model_id, revision) is not None)


def _fail_closed_download_error(model_id: str, revision: str, exc: Exception,
                                has_token: bool) -> RuntimeError:
    text = str(exc)
    lowered = text.lower()
    gated = ("401" in text or "403" in text or "gated" in lowered
             or "access denied" in lowered or "unauthorized" in lowered)
    if gated and not has_token:
        return RuntimeError(
            f"model {model_id!r} is gated and needs an access token: set "
            f"HF_TOKEN to a Hugging Face token with access to {model_id!r}, "
            f"then retry the download ({type(exc).__name__})")
    return RuntimeError(
        f"download of {model_id!r}@{revision[:12]} failed: {text[:200]}")


def check_free_space(cache_dir: str, min_free_gb: float) -> None:
    """Disk preflight: refuse fetch when free < floor (actionable 422)."""
    import shutil as _shutil

    try:
        free_gb = _shutil.disk_usage(cache_dir).free / (1024 ** 3)
    except OSError:
        free_gb = 0.0
    if free_gb < min_free_gb:
        raise RuntimeError(
            f"insufficient disk space in {cache_dir!r}: "
            f"{free_gb:.1f}GB free < {min_free_gb:g}GB required "
            f"(EMBD_MIN_FREE_GB); free space or lower the floor")


def ensure_model_cached(model_id: str, revision: str, cache_dir: str,
                        hf_token: str | None = None) -> dict:
    """Download (if needed) + verify; return ``{snapshot, revision, bytes}``.

    Idempotent under a per-(model, revision) lock: concurrent callers share
    one download. Raises RuntimeError fail-closed (no marker on failure).
    """
    from huggingface_hub import snapshot_download

    lock = _lock_for(model_id, revision)
    with lock:
        if is_downloaded(cache_dir, model_id, revision):
            snap = snapshot_path_for(cache_dir, model_id, revision)
            assert snap is not None
            return {"snapshot": snap, "revision": revision,
                    "bytes": cache_bytes(cache_dir, model_id, revision)}
        os.environ.setdefault("HF_HOME", cache_dir)
        os.environ.setdefault("HF_HUB_CACHE", os.path.join(cache_dir, "hub"))
        os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", cache_dir)
        try:
            # Generous: first pull of a ~GB model on a slow link takes
            # minutes; the hub resumes/retries partial files by default.
            snap = snapshot_download(
                repo_id=model_id, revision=revision,
                cache_dir=os.path.join(cache_dir, "hub"), token=hf_token,
                allow_patterns=list(_ALLOW_PATTERNS),
                ignore_patterns=list(_IGNORE_PATTERNS), max_workers=4)
        except Exception as exc:
            raise _fail_closed_download_error(
                model_id, revision, exc, bool(hf_token)) from exc
        weights = [f for f in _WEIGHT_FILES
                   if os.path.exists(os.path.join(snap, f))]
        if not weights or not os.path.exists(os.path.join(snap, "config.json")):
            raise RuntimeError(
                f"snapshot for {model_id!r}@{revision[:12]} is incomplete "
                f"(missing weights/config.json); not marked ready")
        marker = {"repo": model_id, "revision": revision,
                  "weights": weights,
                  "snapshot": snap, "bytes": cache_bytes(cache_dir, model_id, revision)}
        mname = marker_name(model_id, revision)
        tmp = _contained(cache_dir, mname + ".tmp")
        with open(tmp, "w") as fh:
            json.dump(marker, fh)
        os.replace(tmp, _contained(cache_dir, mname))
        logger.info("embd model cached: %s %s (%d bytes)",
                    model_id, revision[:12], marker["bytes"])
        return {"snapshot": snap, "revision": revision, "bytes": marker["bytes"]}
