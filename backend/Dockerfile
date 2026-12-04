FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models

WORKDIR /app

# Runtime system deps: curl (healthchecks), libpq (psycopg), Tesseract OCR + English data,
# glib/gomp (OpenCV headless and torch runtime).
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    tesseract-ocr \
    tesseract-ocr-eng \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /data/uploads /models \
    && chown -R appuser:appuser /data /models /app

# CPU-only torch first, so sentence-transformers does not pull multi-GB CUDA wheels.
RUN pip install --upgrade pip \
    && pip install --index-url https://download.pytorch.org/whl/cpu torch

# Dependency layer (cached unless pyproject.toml changes).
COPY pyproject.toml /app/pyproject.toml
RUN mkdir -p /app/app && touch /app/app/__init__.py \
    && pip install /app && pip uninstall -y docintel-backend

# Bake the embedding model into the image (copied into the /models volume on first use).
ARG EMBEDDING_MODEL_NAME=sentence-transformers/all-MiniLM-L6-v2
RUN python -c "from sentence_transformers import SentenceTransformer; \
SentenceTransformer('${EMBEDDING_MODEL_NAME}', cache_folder='/models')" \
    && chown -R appuser:appuser /models

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

# Application code.
COPY app /app/app
COPY alembic.ini /app/alembic.ini
COPY alembic /app/alembic
RUN pip install --no-deps /app && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
