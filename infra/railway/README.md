# Railway

Seven services, one project. The stack is the one the scope document names:
Railway for the backend, Vercel for the web app, Chroma self-hosted, S3 for
backups, Sentry for errors.

## The configuration lives in `.railway/railway.ts`

Not here. The `api.json` / `worker.json` / `beat.json` / `mjml.json` files that
used to sit in this directory were Config as Code, which Railway has
deprecated: **services created after 2026-08-28 cannot opt into it**, and the
files stop being read entirely on **2027-01-01**. `railway config migrate
status` confirms no service in `production` ever read them, so they described a
deployment that could never have existed. They are deleted; every setting they
held is now in the authoring file.

```bash
railway config plan     # preview; never changes anything
railway config apply    # create or update the project
```

The tables below stay because they are the quickest readable summary of the
shape of the deployment. The authoring file is the thing that is true.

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

The worker's image also carries Chromium, switched on by its `WITH_BROWSER=1`
variable (a build argument in the Dockerfile): it draws each email's hero as
a picture while building, so the first view has it. The API and Beat are
built without.

## Volumes

Two, and both matter.

- **postgres** — Railway's managed Postgres provisions and grows its own
  volume, so the authoring file does not declare one. 10 GB was the intent,
  but **Hobby caps a volume at 5 GB** (Pro raises it to 50 GB), so 10 GB is
  not reachable on the current plan.
- **chroma** — 5 GB at `/chroma/chroma`, which is the Hobby ceiling exactly.
  Without it the brand knowledge base is rebuilt from nothing on every deploy,
  and the crawl that filled it is not free.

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
