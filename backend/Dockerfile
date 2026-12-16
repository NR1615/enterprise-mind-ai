# One image runs both processes; docker-compose.yml picks the command:
#   API:    uvicorn app.main:app   (the default below)
#   worker: python -m app.workers.ingestion_worker
FROM python:3.13-slim

# Don't write .pyc files; flush logs immediately so `docker logs` is live.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# Copy requirements before the code. Docker caches each layer, so the slow
# pip install step reruns only when requirements.txt changes, not on every edit.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts

# Run as an unprivileged user: a compromised process can't modify the image.
RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

# The slim image has no curl, so the health check uses Python's standard library.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
