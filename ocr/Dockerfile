FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv/ocr/src \
    OCR_MODEL_CACHE=/models

WORKDIR /srv/ocr

# PaddlePaddle CPU needs libgomp (slim lacks it); PaddleOCR's OpenCV needs
# libGL/libglib.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY scripts/ ./scripts/

RUN useradd -m -s /usr/sbin/nologin ocr \
    && mkdir -p /models && chown -R ocr:ocr /srv/ocr /models
USER ocr

EXPOSE 8003

# Internal-only service: Bearer auth via INTERNAL_OCR_TOKEN (env).
# Models download on FIRST RUN into the /models cache volume (never at
# build); warmup at startup proves extraction before /ready goes green.
CMD ["uvicorn", "ocr.api.app:app", "--host", "0.0.0.0", "--port", "8003"]
