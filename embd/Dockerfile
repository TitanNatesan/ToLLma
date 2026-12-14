FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv/embd/src

WORKDIR /srv/embd

COPY requirements.txt ./
# CPU-only box: torch + torchvision from the CPU wheel index (no CUDA).
# torchvision MUST come from this index: the default-PyPI wheel is built
# against a different torch ABI and its ops fail to register (measured).
# Weights download at FIRST RUN into the /models volume (see download
# script), never baked into the image. Default model BAAI/bge-small-en-v1.5
# (~127MB); the Qwen 2B cache layout is reused as-is when switching back.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch>=2.8,<3" "torchvision>=0.23,<1" \
    && pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY scripts/ ./scripts/

RUN useradd -m -s /usr/sbin/nologin embd \
    && mkdir -p /models && chown -R embd:embd /srv/embd /models
USER embd

EXPOSE 8002

# Internal-only service: Bearer auth via INTERNAL_EMBED_TOKEN (env).
CMD ["uvicorn", "embd.api.app:app", "--host", "0.0.0.0", "--port", "8002"]
