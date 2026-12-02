# Environment variables on Railway

Names only. **No value in this file is ever a real one** — this is the
checklist for setting them, not a copy of them.

Set them on the `shared` environment where every service needs them, and on
the individual service where only it does. Railway's `${{Postgres.DATABASE_URL}}`
style references mean the connection strings are never typed by hand.

## Shared — `api`, `worker`, `beat`

| Key | Value | Notes |
|---|---|---|
| `ENV` | `production` | |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` | Railway substitutes it |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` | |
| `CHROMA_URL` | `http://${{chroma.RAILWAY_PRIVATE_DOMAIN}}:8000` | private network, no egress charge |
| `MJML_URL` | `http://${{mjml.RAILWAY_PRIVATE_DOMAIN}}:${{mjml.PORT}}` | |
| `ANTHROPIC_API_KEY` | secret | |
| `ANTHROPIC_MODEL` | `claude-sonnet-5` | every agent, per the scope document |
| `ANTHROPIC_SMALL_MODEL` | `claude-haiku-4-5-20251001` | image tagging only |
| `JWT_SECRET` | secret, 32+ bytes | **generate a new one; do not reuse the dev value** |
| `ENCRYPTION_KEY` | secret | encrypts stored Shopify tokens — same warning |
| `CORS_ORIGINS` | `https://sendox.online` | the frontend's origin, nothing wider |
| `WEB_BASE_URL` | `https://sendox.online` | |
| `PUBLIC_BASE_URL` / `API_BASE_URL` / `TRACKING_BASE_URL` | `https://api.sendox.online` | |
| `PLATFORM_ADMINS` | comma-separated addresses | |
| `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | secret | SES sending |
| `MAIL_FROM` | `…@sendox.online` | |
| `SHOPIFY_API_KEY`, `SHOPIFY_API_SECRET` | secret | |
| `SENTRY_DSN` | per service | `sendox-api` on api, `sendox-worker` on worker and beat |

## Backups — `beat` only

| Key | Notes |
|---|---|
| `BACKUP_S3_BUCKET` | `sendox-backups` |
| `BACKUP_S3_PREFIX` | `pg/` |
| `BACKUP_AWS_ACCESS_KEY_ID` | **a different key from the SES one** |
| `BACKUP_AWS_SECRET_ACCESS_KEY` | S3 only, that bucket only |
| `BACKUP_RETENTION_DAYS` | `7` |

A separate key is not bureaucracy. The SES key can send mail as the brand;
the backup key can write to one bucket. One key with both permissions is one
leak with both.

## chroma

| Key | Value |
|---|---|
| `IS_PERSISTENT` | `TRUE` |
| `PERSIST_DIRECTORY` | `/chroma/chroma` — must match the volume mount |
| `ANONYMIZED_TELEMETRY` | `FALSE` |

## Two that must not be copied from `.env`

`JWT_SECRET` and `ENCRYPTION_KEY`. The development values have been on a
laptop, in a shell history and in a tunnel's logs. Generate fresh ones:

    python -c "import secrets; print(secrets.token_urlsafe(48))"

Rotating `ENCRYPTION_KEY` after a Shopify store is connected makes the stored
token unreadable, so set it before connecting anything in production.
