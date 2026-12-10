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
 *  same for all three and only `start` differs. The QA worker is the one
 *  exception: same source, same root directory, but built from
 *  `Dockerfile.qa`, because it is the only service that opens a browser and
 *  Chromium is a few hundred megabytes nobody else would ever use.
 *
 *  Build context: every Dockerfile copies with paths relative to its own
 *  directory (`COPY src ./src`, `COPY server.js ./`), so the build context has
 *  to be that directory rather than the repository root. `rootDirectory` sets
 *  it and Railway then picks up the `Dockerfile` it finds there, which is why
 *  only the QA service names one with `build.dockerfilePath`.
 *
 *  **No secrets are set here.** Every secret is a reference to a shared
 *  variable on the environment — `ctx.shared.NAME`, which compiles to
 *  `${{shared.NAME}}`. The value is set once in Railway and pointed at from
 *  however many services need it, so a rotation is one edit rather than three,
 *  and nothing sensitive enters git.
 *
 *  Each secret reaches only the services that actually execute the code using
 *  it, which was worth tracing rather than assuming:
 *
 *  - **Backups** are a Celery task (`sendox.backup_database` in `tasks.py`).
 *    Beat only enqueues it; the worker runs it. So `BACKUP_AWS_*` goes to the
 *    worker alone — and deliberately nowhere near the API, which is the only
 *    service exposed to the internet.
 *  - **Mail** is sent only by the worker: `send_email` for transactional and
 *    `sender.deliver_one` for campaigns. The API's routers call
 *    `tasks.queue_email`, which enqueues and never delivers. But the API does
 *    need the SES credential for the control plane — `routers/sending.py`
 *    reads `ses.quota()` and `sending_domains.register()` creates and verifies
 *    identities — so it gets the same key for calls that cannot send a
 *    message.
 *  - **Beat** holds no AWS or Shopify credential at all. It runs a clock.
 */

import {
  defineRailway,
  github,
  image,
  postgres,
  project,
  redis,
  service,
  volume,
} from "railway/iac";

const REPO = "ahsanetr/sendox";
const BRANCH = "main";

/** The API image, run three ways. */
const PYTHON_ROOT = "apps/api";

/** Hobby caps a volume at 5 GB (Pro raises it to 50 GB), so this is the
 *  ceiling here, not a choice. 10 GB is not available on this plan.
 *
 *  5000, not 5120: Railway counts the limit in decimal megabytes, and it
 *  rejects 5 × 1024 with "Max size of 5000 MB on current plan". The whole
 *  change set is atomic, so that one number failed all 72 changes with it. */
const HOBBY_MAX_VOLUME_MB = 5000;

/** Restart on failure, five times, then stop.
 *
 *  Declared here rather than left to the dashboard. An IaC apply resets what
 *  the file does not mention — the same rule that planned the volume's region
 *  as a destructive change — so a restart policy set by hand would be silently
 *  reverted by the next apply. `ON_FAILURE` rather than `ALWAYS` so a
 *  container that exits 0 is not restarted in a loop.
 */
const RESTART: { restartPolicyType: "ON_FAILURE"; restartPolicyMaxRetries: number } = {
  restartPolicyType: "ON_FAILURE",
  restartPolicyMaxRetries: 5,
};

export default defineRailway((ctx) => {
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
  // Region is pinned to the one Railway placed it in. Leaving it out is not
  // neutral: IaC reads the absence as "set region to null", which it treats as
  // a placement change and marks destructive — and moving a volume is how you
  // lose what is on it. It must match where the services run, `iad`.
  const chromaData = volume("chroma-data", {
    region: "iad",
    sizeMB: HOBBY_MAX_VOLUME_MB,
  });

  const chroma = service("chroma", {
    source: image("chromadb/chroma:1.5.9"),
    deploy: RESTART,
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

  /* ------------------------------------------------------------- secrets
   *
   * Referenced, never valued. Grouped by who legitimately needs them, so that
   * adding a service means choosing a group rather than copying a list and
   * quietly widening access.
   */

  /** The two every Python service needs merely to start. `Settings`
   *  validation (`_reject_weak_secrets`) refuses to boot in production while
   *  either is still the development default, so even Beat — which runs a
   *  clock and executes nothing — cannot come up without them. */
  const boot = {
    JWT_SECRET: ctx.shared.JWT_SECRET,
    ENCRYPTION_KEY: ctx.shared.ENCRYPTION_KEY,
    // The URL the application serves on: `sendox_app`, which is neither
    // SUPERUSER nor BYPASSRLS. `DATABASE_URL` stays privileged because
    // Alembic creates the roles and policies and `pg_dump` has to read past
    // them — but nothing that answers a request uses it any more.
    //
    // This took three attempts. The first two failed because the password on
    // the role and the password in the shared variable were set separately
    // and did not match: the api refused to boot, and the worker — which
    // connects lazily — deployed green and then failed every query, which is
    // the worse of the two. Both are now written from one generated value in
    // a single step, and the credential is checked against the role before
    // anything is deployed.
    APP_DATABASE_URL: ctx.shared.APP_DATABASE_URL,
  };

  /** The model. Only where agents actually run, which is not Beat. */
  const model = {
    ANTHROPIC_API_KEY: ctx.shared.ANTHROPIC_API_KEY,
  };

  /** Shopify OAuth. Only the two services that complete the handshake or sync
   *  a store need the app credentials. */
  const shopify = {
    SHOPIFY_API_KEY: ctx.shared.SHOPIFY_API_KEY,
    SHOPIFY_API_SECRET: ctx.shared.SHOPIFY_API_SECRET,
  };

  /** For verifying webhook payloads from Shopify.
   *
   *  **Nothing reads this yet.** There is no webhook endpoint in the codebase:
   *  no route under `/webhooks`, no `X-Shopify-Hmac-Sha256` check, and no
   *  `shopify_webhook_secret` field on `Settings`. The one HMAC check that does
   *  exist — `shopify_oauth.verify_hmac` — signs the *OAuth callback's* query
   *  parameters and uses `SHOPIFY_API_SECRET`, not this.
   *
   *  It is wired to the API alone because that is where it will be needed: a
   *  webhook is an inbound HTTP request, and the API is the only service that
   *  receives any. `Settings` is `extra="ignore"`, so an unread variable is
   *  inert rather than a startup failure.
   */
  const shopifyWebhooks = {
    SHOPIFY_WEBHOOK_SECRET: ctx.shared.SHOPIFY_WEBHOOK_SECRET,
  };

  /** SES. Scoped to sending and to the identity/quota calls behind the
   *  sending-domain screens. Explicitly not the same credential as the
   *  backup one: a key that writes backups must not be able to send mail as
   *  a brand, and a key that sends mail must not be able to delete backups. */
  const sendingMail = {
    AWS_ACCESS_KEY_ID: ctx.shared.AWS_ACCESS_KEY_ID,
    AWS_SECRET_ACCESS_KEY: ctx.shared.AWS_SECRET_ACCESS_KEY,
  };

  /** The nightly `pg_dump` to S3. Worker only — nothing else runs that task. */
  const backups = {
    BACKUP_AWS_ACCESS_KEY_ID: ctx.shared.BACKUP_AWS_ACCESS_KEY_ID,
    BACKUP_AWS_SECRET_ACCESS_KEY: ctx.shared.BACKUP_AWS_SECRET_ACCESS_KEY,
  };

  /** Email images and brand logos, on their own bucket and their own key.
   *
   *  Both the API and the worker write these — the API when an operator
   *  uploads a library design, the worker when it darkens a hero or recolours
   *  a logo during a crawl — so both need them. Beat and MJML write no images.
   *
   *  Without these the code falls back to local disk, which on Railway is
   *  ephemeral: the image survives until the next deploy and the URL to it is
   *  already in sent mail. So this is not optional in production, and the
   *  bucket and region travel with the credentials rather than being
   *  hardcoded here.
   */
  const assets = {
    ASSETS_S3_BUCKET: ctx.shared.ASSETS_S3_BUCKET,
    ASSETS_S3_REGION: ctx.shared.ASSETS_S3_REGION,
    ASSETS_AWS_ACCESS_KEY_ID: ctx.shared.ASSETS_AWS_ACCESS_KEY_ID,
    ASSETS_AWS_SECRET_ACCESS_KEY: ctx.shared.ASSETS_AWS_SECRET_ACCESS_KEY,
    // Swap in CloudFront here when European latency matters; the stored URLs
    // are built from this, so changing it is one variable rather than a
    // rewrite of URLs already sitting in inboxes.
    ASSETS_PUBLIC_BASE_URL: ctx.shared.ASSETS_PUBLIC_BASE_URL,
  };

  /* ------------------------------------------------------------- services */

  /** The only service with a public domain. */
  const api = service("api", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT, checkSuites: true }),
    // Wrapped in a shell because IaC runs `start` in exec form, with no
    // variable expansion: uvicorn received the literal string `$PORT` and
    // exited with "Invalid value for '--port'" on every restart. The old
    // `startCommand` in railway.json was interpolated, so this is a real
    // behavioural difference between the two systems, not a typo.
    //
    // `exec` so uvicorn becomes PID 1 and receives SIGTERM directly; without
    // it the shell holds the signal and the container is killed after the
    // grace period instead of shutting down cleanly.
    //
    // `${PORT:-8000}` because PORT only exists once the service has a target
    // port, and a service that cannot boot cannot be given one.
    start: 'sh -c \'exec uvicorn sendox_api.main:app --host 0.0.0.0 --port "${PORT:-8000}"\'',
    deploy: RESTART,
    // Migrations run here rather than in the start command, so a failed
    // migration fails the deploy and the previous version keeps serving
    // instead of four replicas racing `alembic upgrade head` on boot.
    preDeploy: "alembic upgrade head",
    healthcheck: "/health/live",
    // Generous: a cold start imports the embedding model.
    healthcheckTimeout: 120,
    env: {
      ...wiring,
      ...boot,
      ...model,
      ...shopify,
      // Inbound webhooks will land here and nowhere else. Not read yet.
      ...shopifyWebhooks,
      // For `ses.quota()` and sending-domain verification, not delivery.
      ...sendingMail,
      // Library design uploads are written here.
      ...assets,
      // Who may reach the operator dashboard and the reference importer.
      //
      // The API alone: `dependencies.platform_admin` is the only reader, and
      // it answers 404 to everyone else so a merchant cannot tell the
      // dashboard exists. Unset means *nobody* is an operator, which is the
      // safe default and was also the live state until this was added —
      // `/admin/library` answered 404 to its own author.
      //
      // A shared variable rather than a literal, because the list is both an
      // access control and somebody's personal address, and neither belongs
      // in git. Read from configuration and never from the database, so a
      // write to `users` can never grant it.
      PLATFORM_ADMINS: ctx.shared.PLATFORM_ADMINS,
      SENTRY_DSN: ctx.shared.SENTRY_DSN_API,
    },
  });

  /** Celery. `--pool=threads` is not optional — the default prefork pool
   *  breaks under macOS's fork restrictions locally, and keeping the pool the
   *  same in both places means the worker we test is the worker we ship. */
  const worker = service("worker", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT, checkSuites: true }),
    // `-Q celery` is explicit: without it this worker would also drain the
    // QA and library queues, four browsers at a time, which is the thing the
    // separate service exists to prevent.
    //
    // The other half of that bargain is that every queue named in
    // `worker.task_routes` must appear in some service's `-Q` here, or tasks
    // routed to it sit in Redis for ever with nothing reporting it. That is
    // pinned by a test rather than by remembering — see
    // `tests/test_queues.py`.
    start:
      "celery -A sendox_api.worker.celery_app worker --loglevel=INFO " +
      "--pool=threads --concurrency=4 -Q celery",
    deploy: RESTART,
    // The only service holding every credential, because it is the only one
    // that runs every task: sending, Shopify sync, the agents, and the dump.
    env: {
      ...wiring,
      ...boot,
      ...model,
      ...shopify,
      ...sendingMail,
      ...backups,
      // Darkened heroes and recoloured logos are written here.
      ...assets,
      // Read by the Dockerfile as a build argument: this image is built with
      // Chromium, because the worker that builds an email draws its hero as
      // a picture and the first view should already have it. The API and
      // Beat are built from the same file without it.
      WITH_BROWSER: "1",
      SENTRY_DSN: ctx.shared.SENTRY_DSN_WORKER,
    },
  });

  /** The worker that looks at the emails, and imports references.
   *
   *  Its own service for two reasons, and both are about not starving
   *  anything. It drains the `qa` and `library` queues at concurrency one, so
   *  a review holding a browser open for two minutes cannot sit in front of a
   *  send; and it is the only service built from `Dockerfile.qa`, so Chromium,
   *  its system libraries and poppler are paid for once rather than on every
   *  image.
   *
   *  `library` is here rather than in a service of its own because the work is
   *  the same shape: open a browser, photograph an email, ask a model.
   *
   *  Three at a time rather than one. A file takes about two minutes, so a
   *  batch of thirty-five was an hour of the operator watching a queue, and
   *  almost all of that time is spent waiting — on the model, on a CDN, on a
   *  browser painting. Three is a judgement rather than a measurement: enough
   *  to cut the wait to twenty minutes, few enough that three Chromiums and
   *  three vision calls do not exhaust the service's memory or the account's
   *  rate limit. If either turns out to bite, this is the one number to
   *  change.
   *
   *  It needs the model key — a review is a vision call, and a round that
   *  cannot reach a model is a round that records why — and the asset
   *  credentials, because darkening a hero writes a derived image. */
  const qa = service("qa", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT, checkSuites: true }),
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile.qa" },
    start:
      "celery -A sendox_api.worker.celery_app worker --loglevel=INFO " +
      "--pool=threads --concurrency=3 -Q qa,library",
    deploy: RESTART,
    replicas: 1,
    env: {
      ...wiring,
      ...boot,
      ...model,
      ...assets,
      SENTRY_DSN: ctx.shared.SENTRY_DSN_WORKER,
    },
  });

  /** Beat is its own service because two schedulers would double every
   *  periodic task, so it can never scale past one replica. */
  const beat = service("beat", {
    source: github(REPO, { branch: BRANCH, rootDirectory: PYTHON_ROOT, checkSuites: true }),
    start: "celery -A sendox_api.worker.celery_app beat --loglevel=INFO",
    deploy: RESTART,
    replicas: 1,
    // Beat enqueues and nothing else: no AWS credential, no Shopify
    // credential, no model key. Only what `Settings` needs to boot.
    env: { ...wiring, ...boot, SENTRY_DSN: ctx.shared.SENTRY_DSN_WORKER },
  });

  /** The MJML renderer: a Node sidecar, private, no secrets of its own. */
  const mjml = service("mjml", {
    source: github(REPO, { branch: BRANCH, rootDirectory: "services/mjml", checkSuites: true }),
    start: "node server.js",
    deploy: RESTART,
    healthcheck: "/health",
    healthcheckTimeout: 60,
    env: { NODE_ENV: "production", PORT: "7070" },
  });

  // Every resource the project should have. An apply deletes what this list
  // omits, so nothing may be left out of it.
  return project("sendox", {
    resources: [db, cache, chroma, chromaData, api, worker, qa, beat, mjml],
  });
});
