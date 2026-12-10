FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

# curl for the container healthcheck, and postgresql-client for `pg_dump`:
# the nightly backup shells out to it, and without it the task skips itself
# every night while reporting success — which is the worst shape a backup
# can have. No compiler needed: psycopg[binary] and chromadb ship wheels.
#
# The client comes from PGDG, pinned to 18, because Debian's own
# `postgresql-client` is 17 and Railway's managed Postgres is 18.7 — and
# `pg_dump` refuses to run against a newer server:
#
#     pg_dump: error: aborting because of server version mismatch
#     detail: server version: 18.7; pg_dump version: 17.12
#
# So the nightly backup failed every night on an image built with the
# distribution client. The major must track the server's, not the base
# image's.
#
# The browser is opt-in: see `WITH_BROWSER` at the end of this file. The API
# and Beat never open one and are built without it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] \
https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo "$VERSION_CODENAME")-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && apt-get purge -y --auto-remove gnupg \
    && rm -rf /var/lib/apt/lists/*

# uv from PyPI rather than `COPY --from=ghcr.io/astral-sh/uv` — ghcr.io is not
# reachable from the dev network, and PyPI is.
RUN pip install --no-cache-dir uv

WORKDIR /app

# Dependency layer: cached unless pyproject/uv.lock change.
COPY pyproject.toml uv.lock* README.md ./
RUN uv sync --extra ai --no-install-project

COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
# The operational scripts: the brand evaluation, the design evaluation, the
# asset migration. A few kilobytes, and they are run where the data is.
COPY scripts ./scripts
RUN uv sync --extra ai

# Bake the local embedding model (all-MiniLM-L6-v2, ~79MB) into the image.
# Otherwise every container start re-downloads it from S3, which on a slow link
# takes minutes and makes the healthcheck fail before the app is ready.
RUN uv run python -c "\
from chromadb.api.types import DefaultEmbeddingFunction; \
DefaultEmbeddingFunction()(['warmup']); \
print('embedding model cached')"

# A browser, for the one service built from this file that draws: the worker
# that builds an email composes its hero as a picture, so the first view a
# merchant gets already has it. Before this only the QA worker could draw,
# and the first view showed a plain hero that was swapped a minute later.
#
# Opt-in by build argument, which Railway fills from the service's variable
# of the same name. Set `WITH_BROWSER=1` on `worker` and nowhere else: the
# API and Beat stay a few hundred megabytes smaller, and one Dockerfile still
# builds all three. The steps are the ones `Dockerfile.qa` uses.
ARG WITH_BROWSER=""
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN if [ -n "$WITH_BROWSER" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends nodejs npm \
        && cd scripts \
        && npm install --omit=dev --no-audit --no-fund \
        && npx playwright install --with-deps chromium \
        && npm cache clean --force \
        && rm -rf /var/lib/apt/lists/*; \
    fi

EXPOSE 8000
CMD ["uvicorn", "sendox_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
