FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv/ocr/src

WORKDIR /srv/ocr

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

EXPOSE 8003

# Internal-only service: Bearer auth via INTERNAL_OCR_TOKEN (env).
CMD ["uvicorn", "ocr.api.app:app", "--host", "0.0.0.0", "--port", "8003"]
