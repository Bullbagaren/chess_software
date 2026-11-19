# syntax=docker/dockerfile:1

# ---------- Stage 1: build the virtualenv ----------
FROM python:3.12-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Create the venv that will be copied into the final image
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt


# ---------- Stage 2: runtime image ----------
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    STOCKFISH_PATH=/usr/games/stockfish

# Stockfish engine for server-side analysis
RUN apt-get update \
    && apt-get install -y --no-install-recommends stockfish \
    && rm -rf /var/lib/apt/lists/*

# Non-root user
RUN useradd --create-home --uid 1000 chess

# Copy the prepared venv from the builder
COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=chess:chess alembic.ini ./
COPY --chown=chess:chess alembic ./alembic
COPY --chown=chess:chess app ./app
COPY --chown=chess:chess scripts ./scripts

# Persistent data (SQLite DB, uploaded PGNs) — mounted as a volume
RUN mkdir -p /app/data && chown chess:chess /app/data
VOLUME ["/app/data"]

USER chess

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

# Apply database migrations, then start the server.
# Bind to 0.0.0.0 so other devices on the network can reach it.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'"]
