# syntax=docker/dockerfile:1

# ---------- Stage 1: build the virtualenv ----------
FROM python:3.12-slim-trixie AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Create the venv that will be copied into the final image
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt


# ---------- Stage 2: Swiss pairing engine ----------
# bbpPairings: FIDE (Dutch) system, rules in force from 1 Feb 2026. Apache-2.0.
# Engine of the FIDE-endorsed SwissSys. Prebuilt for Linux x86-64 only, and needs
# glibc 2.38+ — the reason the images use Debian 13 (trixie) rather than 12 (bookworm).
FROM python:3.12-slim-trixie AS pairing-engine
ADD --checksum=sha256:bffd2d5a4dc9d86eb3d9886339e8ca446d88683f77559f0889ea0d2040e7d827 \
    https://github.com/BieremaBoyzProgramming/bbpPairings/releases/download/v6.0.0/bbpPairings-v6.0.0-x86_64-pc-linux.tar.gz \
    /tmp/bbpPairings.tar.gz
RUN mkdir /bbp && tar -xzf /tmp/bbpPairings.tar.gz -C /bbp --strip-components=1


# ---------- Stage 3: runtime image ----------
FROM python:3.12-slim-trixie AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    DATA_DIR=/app/data

# No chess engine is shipped: admins upload engines (e.g. Stockfish) on Admin → Engines.
# They are stored in the data volume, /app/data/engines.

# Swiss pairing engine (see stage 2) + its license
COPY --from=pairing-engine /bbp/bbpPairings.exe /usr/local/bin/bbpPairings
COPY --from=pairing-engine /bbp/LICENSE.txt /bbp/Apache-2.0.txt /usr/share/doc/bbpPairings/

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
# X-Forwarded-For / -Proto are only believed from the addresses in FORWARDED_ALLOW_IPS
# (docker-compose.yml sets Caddy's); uvicorn's default is 127.0.0.1 only.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
