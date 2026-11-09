FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv/embd/src

WORKDIR /srv/embd

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

EXPOSE 8002

# Internal-only service: Bearer auth via INTERNAL_EMBED_TOKEN (env).
CMD ["uvicorn", "embd.api.app:app", "--host", "0.0.0.0", "--port", "8002"]
