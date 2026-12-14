FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-kor \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY tests ./tests
COPY entrypoint.sh ./entrypoint.sh

RUN pip install --upgrade pip && \
    pip install --no-cache-dir ".[dev]" && \
    chmod +x /app/entrypoint.sh && \
    mkdir -p /app/uploads /app/storage/uploads /app/storage/pdfs /app/storage/inbox

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
