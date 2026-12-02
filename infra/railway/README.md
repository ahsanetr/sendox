# Railway

Seven services, one project. The stack is the one the scope document names:
Railway for the backend, Vercel for the web app, Chroma self-hosted, S3 for
backups, Sentry for errors.

| Service | Source | Start command |
|---|---|---|
| `api` | `apps/api/Dockerfile` | `uvicorn sendox_api.main:app --host 0.0.0.0 --port $PORT` |
| `worker` | `apps/api/Dockerfile` | `celery -A sendox_api.worker.celery_app worker --loglevel=INFO --pool=threads --concurrency=4` |
| `beat` | `apps/api/Dockerfile` | `celery -A sendox_api.worker.celery_app beat --loglevel=INFO` |
| `mjml` | `services/mjml/Dockerfile` | `node server.js` |
| `postgres` | Railway Postgres 16 | — |
| `redis` | Railway Redis 7 | — |
| `chroma` | `chromadb/chroma:1.5.9` | — |

`api` and `worker` share one image on purpose: the worker needs the same
models, settings and clients, and a second package would mean duplicating
all of it. That is why there is one Dockerfile, not two.

## Volumes

Two, and both matter.

- **postgres** — 10 GB. Railway's managed Postgres has its own.
- **chroma** — 5 GB at `/chroma/chroma`. Without it the brand knowledge base
  is rebuilt from nothing on every deploy, and the crawl that filled it is
  not free.

## Why the worker uses `--pool=threads`

The default prefork pool forks after the module imports, and on macOS that
deadlocks in the Anthropic client. Threads are also the right shape for this
workload, which is almost entirely waiting on somebody else's network.

## Playwright

Deliberately not in the image. Nothing at runtime uses it — the screenshot
scripts and the mobile check are development tools. It arrives with CP4's
visual QA, and until then it would be four hundred megabytes and idle RAM
for nothing.

## Migrations

`alembic upgrade head` runs as the `api` service's pre-deploy command, so it
happens once per deploy rather than once per container. A failed migration
fails the deploy and the previous version keeps serving.
