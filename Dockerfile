FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# tzdata lets log timestamps follow the TZ variable (e.g. Europe/Madrid).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1) Dependencies first, in their own layer: a code-only change does not
#    reinstall them. A stub package is enough for pip to resolve pyproject.toml.
COPY pyproject.toml README.md ./
RUN mkdir -p src/marketbot && touch src/marketbot/__init__.py \
    && pip install . && pip uninstall -y market-alert-bot && rm -rf src

# 2) The application itself.
COPY src ./src
RUN pip install --no-deps . && rm -rf build src/*.egg-info
COPY config ./config

# Run as an unprivileged user. /app/data holds the SQLite database (a volume).
RUN useradd --create-home --uid 10001 bot \
    && mkdir -p /app/data && chown bot:bot /app/data
USER bot
VOLUME ["/app/data"]

HEALTHCHECK --interval=5m --timeout=10s --start-period=2m --retries=2 \
    CMD ["python", "-m", "marketbot", "healthcheck"]

CMD ["python", "-m", "marketbot", "run"]
