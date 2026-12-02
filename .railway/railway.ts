/** Sendox on Railway, as code.
 *
 *  This replaces `infra/railway/*.json`. Config as Code (railway.json /
 *  railway.toml) is deprecated: new services cannot opt into it at all, and the
 *  existing files stop being read on 2027-01-01. So the per-service JSON in
 *  `infra/railway/` could never have attached to these services, which is the
 *  blocker found in the dashboard.
 *
 *  Four services share one repository and two of them share a Dockerfile. The
 *  API, the Celery worker and Celery Beat are the same image run three ways —
 *  identical code, different entrypoints — which is why `rootDirectory` is the
 *  same for all three and only `start` differs.
 *
 *  Build context: both Dockerfiles copy with paths relative to their own
 *  directory (`COPY src ./src`, `COPY server.js ./`), so the build context has
 *  to be that directory rather than the repository root. `rootDirectory` sets
 *  it, and Railway then picks up the `Dockerfile` it finds there. There is no
 *  `dockerfilePath` key in the IaC DSL because the root directory makes one
 *  unnecessary.
 *
 *  **No secrets are set here.** Every secret is declared with `preserve()`,
 *  which names the variable so this file documents the full contract while
 *  leaving the value to whatever is already in Railway. Applying this can
 *  therefore never overwrite a key, and the values never enter git.
 */

import {
  defineRailway,
  github,
  image,
  postgres,
  preserve,
  project,
  redis,
  service,
  volume,
} from "railway/iac";

const REPO = "ahsanetr/sendox";
const BRANCH = "main";

/** The API image, run three ways. */
const PYTHON_ROOT = "apps/api";

/** Hobby caps a volume at 5 GB (Pro raises it to 50 GB), so 5 GB is the
 *  ceiling here, not a choice. 10 GB is not available on this plan. */
const HOBBY_MAX_VOLUME_MB = 5120;

export default defineRailway(() => {
  /* ----------------------------------------------------------------- stores
   *
   * Railway owns the volume for a managed database, so neither of these takes
   * a `volume(...)`: the helper describes the database intent and the platform
   * provisions and grows the disk behind it.
   */
  const db = postgres("Postgres");
  const cache = redis("Redis");

  /* Chroma is not a Railway managed database, so it is an ordinary service
   * from an image and it does need its own volume. The tag is pinned to the
   * same 1.5.9 that docker-compose runs locally: an unpinned `latest` would
   * mean the vector store silently changes version between the laptop and
   * production, and a collection written by one version is not guaranteed
   * readable by another.
   */
  const chromaData = volume("chroma-data", { sizeMB: HOBBY_MAX_VOLUME_MB });

  const chroma = service("chroma", {
    source: image("chromadb/chroma:1.5.9"),
    volumeMounts: { "/chroma/chroma": chromaData },
    env: {
      IS_PERSISTENT: "TRUE",
      ANONYMIZED_TELEMETRY: "FALSE",
      PERSIST_DIRECTORY: "/chroma/chroma",
    },
  });

  /* ------------------------------------------------------- shared settings
   *
   * Everything here is non-secret: hostnames, regions, model names. Secrets
   * are listed separately below so that the difference is visible rather than
   * remembered.
   *
   * `*.railway.internal` is private networking. It costs nothing in egress and
   * keeps Postgres, Redis, Chroma and MJML off the public internet entirely —
   * none of them gets a public domain.
   */
  const wiring = {
    ENV: "production",
    LOG_LEVEL: "INFO",

    DATABASE_URL: db.env.DATABASE_URL,
    REDIS_URL: cache.env.REDIS_URL,
    CHROMA_URL: "http://chroma.railway.internal:8000",
    MJML_URL: "http://mjml.railway.internal:7070",

    // Sydney, matching the sendox-backups bucket. Cross-region writes to S3
    // would work but would be billed as inter-region transfer.
    AWS_REGION: "ap-southeast-2",
    BACKUP_S3_BUCKET: "sendox-backups",
    BACKUP_S3_PREFIX: "pg/",
    BACKUP_RETENTION_DAYS: "7",

    WEB_BASE_URL: "https://sendox.online",
    API_BASE_URL: "https://api.sendox.online",
    CORS_ORIGINS: "https://sendox.online",
  };

  /** Declared, never valued. `preserve()` keeps whatever Railway already has,
   *  so these names are documented here without the values living in git. */
  const secrets = {
    JWT_SECRET: preserve(),
    ENCRYPTION_KEY: preserve(),
    ANTHROPIC_API_KEY: preserve(),
    SENTRY_DSN: preserve(),
    // SES, for sending. Separate from the backup key on purpose: the backup
    // credential must not be able to send mail as the brand.
    AWS_ACCESS_KEY_ID: preserve(),
    AWS_SECRET_ACCESS_KEY: preserve(),
    BACKUP_AWS_ACCESS_KEY_ID: preserve(),
    BACKUP_AWS_SECRET_ACCESS_KEY: preserve(),
    SHOPIFY_API_KEY: preserve(),
    SHOPIFY_API_SECRET: preserve(),
  };

  /* ------------------------------------------------------------- services */

  /** The only service with a public domain. */
  const api = service("api", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT }),
    start: "uvicorn sendox_api.main:app --host 0.0.0.0 --port $PORT",
    // Migrations run here rather than in the start command, so a failed
    // migration fails the deploy and the previous version keeps serving
    // instead of four replicas racing `alembic upgrade head` on boot.
    preDeploy: "alembic upgrade head",
    healthcheck: "/health/live",
    // Generous: a cold start imports the embedding model.
    healthcheckTimeout: 120,
    env: { ...wiring, ...secrets },
  });

  /** Celery. `--pool=threads` is not optional — the default prefork pool
   *  breaks under macOS's fork restrictions locally, and keeping the pool the
   *  same in both places means the worker we test is the worker we ship. */
  const worker = service("worker", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT }),
    start:
      "celery -A sendox_api.worker.celery_app worker --loglevel=INFO --pool=threads --concurrency=4",
    env: { ...wiring, ...secrets },
  });

  /** Beat is its own service because two schedulers would double every
   *  periodic task, so it can never scale past one replica. */
  const beat = service("beat", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT }),
    start: "celery -A sendox_api.worker.celery_app beat --loglevel=INFO",
    replicas: 1,
    env: { ...wiring, ...secrets },
  });

  /** The MJML renderer: a Node sidecar, private, no secrets of its own. */
  const mjml = service("mjml", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "services/mjml" }),
    start: "node server.js",
    healthcheck: "/health",
    healthcheckTimeout: 60,
    env: { NODE_ENV: "production", PORT: "7070" },
  });

  // Every resource the project should have. An apply deletes what this list
  // omits, so nothing may be left out of it.
  return project("sendox", {
    resources: [db, cache, chroma, chromaData, api, worker, beat, mjml],
  });
});
