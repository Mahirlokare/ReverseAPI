# Backend Dockerfile
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    git \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Create non-root runtime user shared by API and Celery worker
RUN useradd --create-home --shell /bin/bash appuser

# Install Python dependencies
COPY pyproject.toml .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -e . && \
    pip install --no-cache-dir '.[dev]'

# Install Playwright Chromium into shared path readable/executable by appuser
RUN mkdir -p /ms-playwright && \
    playwright install --with-deps chromium && \
    chmod -R a+rX /ms-playwright

# Copy application code and prepare writable storage directory
COPY . .
RUN mkdir -p /app/storage && chown -R appuser:appuser /app /ms-playwright

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
