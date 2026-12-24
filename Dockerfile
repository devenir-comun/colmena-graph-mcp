# syntax=docker/dockerfile:1
FROM python:3.15-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apk add --no-cache git

COPY pyproject.toml README.md LICENSE NOTICE ./
COPY app ./app
COPY core ./core
COPY infra ./infra
COPY scripts ./scripts

ARG EXTRAS=""
RUN if [ -n "$EXTRAS" ]; then \
        python -m pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore ".[${EXTRAS}]"; \
    else \
        python -m pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore .; \
    fi \
    && adduser -D -u 10001 -s /sbin/nologin colmena \
    && mkdir -p /workspace \
    && chown colmena:colmena /workspace \
    && rm -rf /app

USER colmena
WORKDIR /workspace

# Mount the target repository at /workspace (default COLMENA_TARGET_REPO)
# or set COLMENA_TARGET_REPO to another mounted path.
ENTRYPOINT ["colmena-graph-mcp"]
