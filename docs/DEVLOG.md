# Sendox — development log

What was built, why it was built that way, and what broke along the way. Written to be read
alongside the code: each entry names the files involved so you can go and look.

- **Scope (requirements):** `Sendox_Scope_Updated.docx` — 25 modules
- **Plan (sequencing):** `docs/BUILD-PLAN.md`
- **Environment gotchas:** `docs/DEV-ENVIRONMENT.md`
- **Live status:** http://localhost:3000 · progress data at `/status/modules`

Newest entry last, so the file reads as a history.

---

## Phase 0.1 + 0.4 — the walking skeleton · 8 Oct 2026

**Goal:** one request that crosses every layer, so later phases have somewhere to land.

### What was built

A monorepo with four runnable pieces:

| Piece | Where | Why it exists |
|---|---|---|
| FastAPI app | `apps/api/src/sendox_api/main.py` | the HTTP API |
| Celery worker + beat | `apps/api/src/sendox_api/worker.py`, `tasks.py` | background jobs (email sending, syncs, AI generation later) |
| Next.js dashboard | `apps/web` | the UI, and our own window into what works |
| MJML sidecar | `services/mjml/server.js` | compiles email markup to cross-client HTML |

Plus `docker-compose.yml` wiring in Postgres, Redis, ChromaDB and Mailpit.

### Concepts worth understanding

**Why the worker shares the API's Python package.** `worker.py` and `main.py` are two *entrypoints*
over one codebase. A worker needs the same database models, settings and service clients as the API.
A separate package would mean duplicating all of it and keeping two copies in sync. The compose file
runs the same image with different commands.

**Why MJML is a separate HTTP service.** MJML is a Node library and our backend is Python. Three
options existed: shell out to the `mjml` CLI per render (slow, fragile), reimplement it (absurd), or
run it as a tiny HTTP service the API posts to. The third is what `services/mjml` is — about 80
lines, no state, no database. `clients/mjml.py` is the Python side.

**The readiness endpoint is the centrepiece.** `GET /health/ready` (`health.py`) probes Postgres,
Redis, ChromaDB and MJML *concurrently*, each time-boxed to 3 seconds, and returns a per-service
status with latency:

```json
{"status": "degraded", "checks": {"postgres": {"status": "error", "detail": "connection refused"}}}
```

This matters more than it looks. "Is the stack wired up?" becomes a testable claim rather than a
hope, and when something breaks you learn *which* dependency died instead of staring at a generic
500. Note that no probe is allowed to raise — a dead dependency is *reported*, never propagated.

**Liveness vs readiness** is a standard distinction worth knowing: *liveness* asks "is this process
alive?" (restart me if not), *readiness* asks "can I serve traffic?" (stop sending me requests if
not). They have different endpoints because they have different consequences.

### What we hit

1. **`ghcr.io` is unreachable on this network.** Both `brew install uv` and the Dockerfile's
   `COPY --from=ghcr.io/astral-sh/uv` failed. The Dockerfile now does `pip install uv` from PyPI.
   *Do not "optimise" that back* — it will build in CI and fail here.
2. **No IPv6 route, but Docker tried IPv6 anyway.** Docker resolved Docker Hub's AAAA records and
   failed with `no route to host`, never falling back to IPv4. Fixed with `{"ipv6": false}` in
   `~/.docker/daemon.json`.
3. **A test found a real bug.** The readiness route resolved settings through a cached
   `get_settings()`, so it ignored the settings `create_app(settings)` was handed — a test pointing
   probes at dead ports still hit the live services and passed for the wrong reason. Fixed by adding
   `dependencies.py`, which reads settings off `app.state` per request. Worth internalising: a test
   that passes for the wrong reason is worse than no test.

### Verified

`make verify` — 15 checks against live services. 17 API tests, 3 MJML tests, ruff + mypy strict +
eslint clean.

---

## Phase 0.2 — schema and tenant isolation · 8 Oct 2026

**Goal:** a database schema, migrations, and the guarantee that one brand can never read another's
data.

### What was built

Alembic migrations and four tables (`apps/api/src/sendox_api/models/`): `tenants` (workspaces),
`users`, `memberships` (who may do what, where) and `audit_logs`.

`db.py` exposes the only correct ways to reach the database:

- `tenant_session(settings, tenant_id)` — can see exactly one workspace's rows
- `user_session(settings, user_id)` — can see which workspaces one person belongs to
- `global_session(settings)` — for `users` and `tenants`; sees **no** tenant-scoped rows at all

### The central idea: isolation belongs in the database

The naive approach is `WHERE tenant_id = ?` in every query. It works until the one query somebody
forgets, and then one customer sees another's data. That is the classic multi-tenant SaaS failure.

Instead we use **Postgres row-level security (RLS)**. Each tenant-scoped table carries a policy:

```sql
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON audit_logs
  USING      (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
```

`USING` filters what you can *read*; `WITH CHECK` constrains what you can *write*. The session
announces its context with `set_config('app.current_tenant_id', '<uuid>', true)` — the `true` makes
it **transaction-local**, which is what stops a pooled connection from carrying one request's
identity into the next.

The result: a query that forgets to filter by workspace returns **nothing**, and an insert labelled
with the wrong tenant is **refused**. The mistake becomes a bug you notice immediately rather than a
breach you notice never.

### The bug that made this real

The policies existed. `pg_policy` listed them. A cross-tenant read **still returned the other
tenant's rows.**

Cause: **Postgres skips RLS entirely for superusers**, even with `FORCE`. The official Postgres
Docker image makes `POSTGRES_USER` the bootstrap superuser. And that user cannot be demoted —
`ALTER ROLE sendox NOSUPERUSER` fails with *"the bootstrap user must have the SUPERUSER attribute"*.

The fix (in the initial migration and `db.py`):

- a `sendox_app` role — `NOLOGIN NOSUPERUSER`, so nothing can connect as it and it needs no password
- it holds DML on `public`, with `ALTER DEFAULT PRIVILEGES` so future tables are covered automatically
- every application session runs `SET LOCAL ROLE sendox_app` before touching data, making
  `current_user` a non-superuser so policies apply
- migrations keep running as the owner, which still needs full rights

`tests/test_rls.py::test_application_sessions_are_not_superuser` guards the precondition. Without it,
every isolation test after it could pass vacuously. **The lesson: a structural check ("does a policy
exist?") passed happily while the behaviour was broken. Only a behavioural test caught it.**

### Verified

7 isolation tests, including that inserting a row for another tenant is refused. `/status/database`
reports the same facts at runtime with a single `enforced` flag, shown on the dashboard.

---

## Phase 0.5 — brand knowledge vector store · 8 Oct 2026

**Goal:** the retrieval half of the RAG pipeline (scope M7/M8), plus the LLM transport.

### What RAG is, briefly

Retrieval-Augmented Generation. Instead of fine-tuning a model on each brand, you keep the brand's
own text in a searchable store, fetch the most relevant pieces at generation time, and paste them
into the prompt. The model stays generic; the *context* is brand-specific. Far cheaper than training,
and updating the brand's knowledge is just re-indexing text.

### How search by meaning works

Text is converted to an **embedding** — a vector of 384 numbers positioned so that text with similar
meaning lands nearby. A query becomes a vector the same way, and retrieval is "find the nearest
stored vectors", measured by cosine distance.

That is why this works:

```
query: "can I send something back if it does not fit"
top hit: "Returns accepted within 60 days, worn or unworn."   (similarity 0.60)
```

The stored sentence contains neither "send" nor "back". Keyword search finds nothing; meaning-based
search finds the right answer. This is the mechanism the Copywriting Agent will rely on in M10.

### What was built

`apps/api/src/sendox_api/clients/chroma.py`:

- **one Chroma collection per workspace**, named `brand-<tenant_id>`
- embeddings computed **locally** — all-MiniLM-L6-v2 via ONNX, 384 dimensions, no API key, no
  per-call cost (the scope allows this: M7 FE-2 says "OpenAI text-embedding-3-small **or open-source
  alternative**")
- `upsert` replaces by id rather than appending, so re-crawling a storefront does not multiply the
  knowledge base (M7 FE-5)

**Isolation here is a different mechanism from Postgres, and that is worth noticing.** Chroma has no
row-level security. The boundary is the collection name — so no function in that module accepts a
collection name from a caller; it is always *derived* from a tenant id. Same guarantee, enforced a
different way, because the tool is different.

`clients/claude.py` is the LLM transport: model choice, and a clear "is it configured?" answer so a
missing API key produces a readable message rather than a stack trace mid-request.

### Two bugs worth learning from

**1. Embedding blocked the event loop.** Chroma's client is synchronous and embedding takes seconds.
Called directly from an `async def` handler, it blocked the entire event loop — a concurrent
10-second health check timed out, which is how we noticed.

Why: an async server runs one thread handling many requests by switching whenever a request `await`s.
Synchronous CPU or blocking I/O never yields, so *every other request waits*. The fix is
`asyncio.to_thread`, which moves the blocking call to a thread pool:

```python
async def aquery(settings, tenant_id, text, top_k=DEFAULT_TOP_K):
    return await asyncio.to_thread(query, settings, tenant_id, text, top_k)
```

Request handlers use the `a`-prefixed wrappers; Celery tasks can call the sync versions directly
because a worker process is not serving other requests. `tests/test_event_loop.py` pins it: a health
check must answer within 3 seconds while a seed is in flight. **The same caution applies to
SQLAlchemy, which is synchronous here too.**

**2. The 79MB model was re-downloaded on every container start**, taking ~2 minutes on this
connection, so the API never became healthy. Now baked into the image at build time, and the startup
warmup is a *background task* rather than awaited — a cold cache must never block readiness.

### Verified

7 vector-store tests including that one workspace cannot retrieve another's chunks. Dashboard panel
with seed / semantic search / drop.

---

## Phase 0.3 + 1.1 (M1) — accounts, workspaces and roles · 9 Oct 2026

**Goal:** real authentication, workspaces people can switch between, and roles that are actually
enforced. This is the prerequisite for connecting a Shopify store, because a store connects *to* a
workspace.

### What was built

| Area | Files |
|---|---|
| Password hashing, JWTs, one-time tokens | `security.py` |
| Transactional email | `email.py`, `tasks.py` |
| Registration, verification, login, reset | `services/auth.py`, `routers/auth.py` |
| Workspaces, roles, invitations | `services/workspaces.py`, `routers/workspaces.py` |
| Accepting an invitation | `routers/invitations.py` |
| Who-is-this / what-may-they-do | `dependencies.py` |
| Web UI | `apps/web/src/app/account/`, `components/auth-panel.tsx`, `components/workspace-panel.tsx` |

### Security decisions, and the reasoning

**Passwords use Argon2id** (`pwdlib`), not SHA-256. General-purpose hashes are *fast*, which is
exactly wrong for passwords — fast means an attacker with the database can try billions of guesses.
Argon2id is deliberately slow and memory-hard. It won the Password Hashing Competition and is the
current default recommendation.

**Email tokens are stored hashed, never in plaintext.** `generate_email_token()` returns
`(token_for_the_link, sha256_to_store)`. The plaintext exists only long enough to build the email.
If the database leaks, nobody can replay a verification or reset link.

Note SHA-256 is correct *here* while being wrong for passwords. The reason: the token already has 256
bits of entropy, so there is nothing to brute-force — and unlike Argon2 it stays fast and indexable.
Choice of hash follows the threat, not habit.

**Sessions are JWTs in httpOnly cookies.** `httponly` means page scripts cannot read the cookie, so
an XSS bug cannot steal the session. `samesite=lax` limits cross-site sending. `secure` is set in
production so it never travels over plain HTTP. A `Bearer` header is also accepted, for scripts and
the API docs.

**The signing key is validated at startup.** HS256 needs ≥32 bytes of key material (RFC 7518 §3.2);
PyJWT warned that our 18-byte dev default was too short. `config.py` now *refuses to start a
production app* with a short or default secret. Failing at boot beats discovering a forged token
later.

**Timing attacks and enumeration.** Three places deliberately give away nothing:

- login hashes a dummy password when the account does not exist, so response time does not reveal
  which addresses are registered
- `forgot-password` answers identically for known and unknown addresses
- a non-member asking for a workspace gets **404, not 403** — 403 would confirm it exists

### Roles

Four roles ranked `viewer < editor < admin < owner`, so "does this role suffice?" is one comparison
(`services/workspaces.ROLE_RANK`). Two rules deserve attention:

- **only an owner may create or unmake another owner** — an admin must not be able to hand out
  ownership of a brand
- **a workspace can never lose its last owner** — both demotion and removal check the owner count and
  return 409, otherwise a workspace becomes permanently unmanageable

### Three design problems and how they were solved

**1. Creating a workspace is a chicken-and-egg under RLS.** The owner's `memberships` row cannot be
inserted without tenant context (`WITH CHECK` rejects it), but there is no context until the
workspace exists. Solution: `db.adopt_tenant()` switches the *open transaction* into the new
workspace's context between the two inserts. Safe because the setting is transaction-local.

**2. "List my workspaces" is legitimately cross-tenant.** `memberships` is RLS-protected, so neither
a tenant session nor a global session can answer "which workspaces does this person belong to?".
Rather than exempt the query, a **second policy** expresses the permission in the database:

```sql
CREATE POLICY own_memberships ON memberships
  FOR SELECT USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
```

Multiple permissive policies are OR'ed, so a tenant session sees that workspace's rows and a
`user_session` sees its own rows across all workspaces. It is **SELECT-only on purpose** — a
permissive `WITH CHECK` would let anyone insert themselves into any workspace.

**3. Invitations cannot be RLS-protected.** An invitation must be readable by its token *before* the
recipient belongs to the workspace, so there is no tenant context to set and a policy would hide the
row from the only request that needs it. It is therefore the one table carrying a `tenant_id` without
a policy; the boundary is the token (256 bits, stored hashed) and every listing query filters by
tenant explicitly. The exception is documented in `models/invitation.py` — **an undocumented
exception is how a system quietly stops being secure.**

### Deviation from the scope document: NextAuth.js

The scope names NextAuth.js. We did not use it, and this needs your supervisor's awareness.

NextAuth's value is third-party identity providers (Google, GitHub). Sendox does not need them —
Shopify OAuth is *app installation*, not user login. Using NextAuth purely to wrap our own
credentials endpoint would add a dependency and a second session representation for no gain.

Instead `apps/web/src/lib/session.tsx` holds a small session context over the API's httpOnly cookie.
If social login is ever wanted, that one module is what changes. **Tell your supervisor; if they
want NextAuth specifically, it is a contained swap.**

### GDPR account deletion (FE-3)

`services/auth.delete_account()` spans three session scopes, because none of them may see everything:
a `user_session` to find the workspaces, a `tenant_session` per workspace to check whether anyone
else remains, and a `global_session` to delete. Workspaces with other members survive and lose the
member; workspaces nobody else belongs to are deleted, cascading to all their data.

### Testing notes

The suite creates real accounts in the development database. `tests/conftest.py` has a
session-scoped fixture that purges everything at `@example.com` afterwards, so repeated runs do not
accumulate junk. One early test asserted an exact workspace slug and broke once a workspace of that
name already existed — relaxed to assert the prefix, with uniqueness covered by its own test.
**Assert the contract, not an accident of your database.**

### Verified

- **71 API tests** (16 auth, 16 workspaces/roles, 7 isolation, plus earlier phases)
- 12 new end-to-end checks in `make verify`, covering confirmation gating, single-use links, httpOnly
  cookies, 404-for-non-members, role enforcement and the last-owner rule
- the browser path verified with a cookie jar: register → confirm → `/auth/me` with **no bearer
  token** → logout clears it
- ruff + mypy strict + eslint clean

### One more environment trap

A worker started with Celery's default **prefork** pool accepted tasks and failed every one with
`ValueError: not enough values to unpack (expected 3, got 0)` from inside `fast_trace_task`. The
forked child never receives the worker-optimisation state — a macOS fork-safety problem, not a bug in
our code. The same worker is fine inside the Linux Docker image.

`make dev-worker` therefore uses `--pool=threads`. Our work is I/O bound (SMTP, HTTP to Shopify and
Anthropic, database queries), so threads suit it regardless. Compose keeps prefork, because that is
what production runs and CI should exercise it. **If you ever start a worker by hand, pass
`--pool=threads`** or tasks fail in a way that looks like your code is broken.

### Deferred from M1

TOTP two-factor authentication (FE-2 marks it optional) and notification preferences. Everything else
in M1 is done.

---

## Anthropic key setup · 9 Oct 2026

The first key supplied was an **unscoped user key** (`sk-ant-usr-…`). The API rejected every call:

> This API key is not scoped to a workspace, so this request must include the
> `anthropic-workspace-id` header.

Two ways forward, both now supported: create a **workspace-scoped key** in the Console (`sk-ant-api03-…`,
which carries its own workspace and needs nothing else), or set `ANTHROPIC_WORKSPACE_ID` alongside the
user key — `clients/claude.py` sends it as a default header when present.

Two related fixes while reading the current API guidance:

- **`max_tokens` was far too small.** The health-check call used `max_tokens=16`. On current models
  thinking is on by default and **thinking tokens count against `max_tokens`**, so a tight ceiling gets
  consumed by reasoning and returns empty text — a failure that looks like the model ignoring you. The
  client default is now 16,000.
- A latent bug surfaced here: `config.py` resolved the repo root with `parents[3]`, which is `apps/`,
  not the repository root — so **`.env` was never being read**. Nothing failed loudly because Docker
  passes environment variables directly and an unset API key just looks like "not configured yet".
  Fixed to `parents[4]`, with a test asserting `.env.example` and `docker-compose.yml` sit beside it.

**The model stays `claude-sonnet-5`**, matching the scope document's choice of a Sonnet-tier model.
Opus is roughly 2.5× the price; Sonnet is the right default for generating marketing copy at volume.

## First CI run — three failures, all real · 9 Oct 2026

The GitHub token finally had the `workflow` scope, so `ci.yml` could be pushed and ran for the first
time. All four jobs failed, and every failure was a genuine defect rather than CI noise. This is the
argument for CI in one run: each of these passed locally.

**1. The container could not start at all — caused by the previous fix.** Resolving the repository
root as `Path(__file__).parents[4]` is correct inside the repository
(`apps/api/src/sendox_api/config.py`) but the container image flattens the tree to
`/app/src/sendox_api/config.py`, where there is no fourth parent:

```
File "/app/src/sendox_api/config.py", line 10
  _REPO_ROOT = Path(__file__).resolve().parents[4]
IndexError: 4
```

Counting parents encodes an assumption about directory depth that differs per environment. Replaced
with an upward search for a marker file (`docker-compose.yml`, chosen because it is committed, unlike
`.env`), falling back harmlessly when no repository is present — which is exactly the container's
situation, where configuration comes from the environment anyway.

**2. The API job never ran migrations**, so 32 tests failed with `role "sendox_app" does not exist`.
Obvious in hindsight: the test database is created fresh by the GitHub service container, and the
schema *and* that non-superuser role both come from a migration. Added an `alembic upgrade head` step
before the test step.

**3. `pnpm install --frozen-lockfile` failed both Node jobs** with
`ERR_PNPM_IGNORED_BUILDS: unrs-resolver`. The fix locally had been `pnpm rebuild`, which papered over
the real cause: pnpm 11 gates dependency install scripts on an `allowBuilds` block in
`pnpm-workspace.yaml`, and it had written a **placeholder** there —
`unrs-resolver: set this to true or false` — which is not a boolean, so the package stayed unapproved.
The `onlyBuiltDependencies` list that was also present is read by `pnpm config` but is not the gate.
`pnpm approve-builds --all` writes the correct block. Verified by deleting every `node_modules` and
installing from scratch, which is what CI does every run.

The lesson worth keeping: **"it works on my machine" was true in all three cases.** A local
environment accumulates state — an already-migrated database, an already-rebuilt native module, a
source tree that happens to be the right depth — and CI has none of it.

## Anthropic API, working · 9 Oct 2026

Three attempts to get a usable key, each failing differently and each worth knowing:

1. **Unscoped key** — `This API key is not scoped to a workspace`. The `sk-ant-usr-` prefix does *not*
   determine this; a user key can be scoped to a workspace in the Console, and the third key was.
2. **Scoped, but no credits** — `Your credit balance is too low to access the Anthropic API`. A
   different 400, and a useful reminder that a working key is not a working account.
3. **Working.** `/dev/ai/ping` returns 200, model `claude-sonnet-5`, 34 input / 4 output tokens.

Every AI feature from here (M9 Strategy, M10 Copywriting, M12 Validation, M19 Optimization) runs
through `clients/claude.py`, so this unblocks all of them.

## Phase 1.2 (M3) — Shopify connect · 9 Oct 2026

**Goal:** a merchant installs Sendox on their own store and approves what it may read — the same
flow Klaviyo uses.

### Custom app vs Partner app — the decision that shaped this

Shopify offers two app types and they are not interchangeable:

| | Custom app | Partner app |
|---|---|---|
| Created in | one store's admin | partners.shopify.com |
| Installs on | **that store only, ever** | any store that approves it |
| Auth | a token the owner copies | OAuth |
| Needs a public URL | no | **yes** |

A custom app can never become a product merchants sign up for — every merchant would have to create
their own app and paste a token in. **Partner app**, therefore, which is what the scope document
already implies (M3 FE-1 OAuth, FE-3 multi-store).

The cost is that Shopify will not redirect to `localhost`, so development needs a public HTTPS URL.
`cloudflared tunnel --url http://localhost:8000` provides one.

### How OAuth works here

1. The merchant types their store handle. We validate it and build an authorize URL pointing at
   **their own admin**, carrying our client id, the scopes we want, our redirect URL, and a `state`.
2. They approve. Shopify redirects back to our callback with `code`, `hmac`, `shop`, `state`.
3. We verify everything (below), then POST the code to `https://{shop}/admin/oauth/access_token`
   with our client secret and receive a token for **that store**.

### The callback is unauthenticated, so everything it trusts is proven

The browser returning from Shopify may carry no session cookie, so the callback cannot be behind
auth. Three checks replace it, and the **order matters**:

- **The shop domain**, validated against `^[a-z0-9][a-z0-9-]*\.myshopify\.com$` — anchored at both
  ends. This runs first because the domain is used to build the URL we redirect to *and* the URL we
  post our client secret to. `store.myshopify.com.attacker.example` passes a naive "contains
  myshopify.com" check and would send our secret to the attacker.
- **The HMAC**, computed over every query parameter except `hmac` itself, sorted and joined, keyed
  with the client secret, compared with `hmac.compare_digest` so a wrong digest cannot be discovered
  byte by byte.
- **The state**, a short-lived JWT carrying the workspace that started the install. Signed rather
  than stored in a table — it already has to survive a round trip through Shopify, and a signature
  carries the workspace without a lookup. This is what stops a CSRF-driven install landing in
  someone else's workspace.

### Storing the token

Unlike a password, the token must be **recoverable** — we send it to Shopify on every request — so
hashing is not an option. AES-256-GCM with a key derived per workspace from one master secret
(`crypto.py`). One leaked key exposes one workspace. The tenant id is authenticated alongside the
ciphertext, so a token row copied into another workspace fails to decrypt. `shopify_stores` is also
row-level-security protected like every other tenant-scoped table.

### The Admin API client

Two things make Shopify awkward, both handled in `clients/shopify.py`:

- **Rate limits** are a leaky bucket — 40 burst, refilling 2/second — and Shopify reports how full it
  is in `X-Shopify-Shop-Api-Call-Limit`. Rather than sprinting into a 429 and backing off, the client
  *slows down as the bucket fills*, so a bulk import runs at a steady pace instead of bursts
  punctuated by failures. A real 429 is still honoured via `Retry-After`.
- **Pagination is cursor-based** through an opaque `Link` header, not page numbers. `paginate()`
  follows it so callers write an ordinary loop. Note the cursor URL carries its own query string, so
  follow-up requests must not re-send the original params — doing so returns the first page forever.

### A routing mistake worth recording

The endpoints were first written as `/shopify/status` and `/shopify/install`, but the workspace
dependency resolves `workspace_id` from the **path** — so every request failed with
`Field required: path.workspace_id`. Split into two routers: the authenticated work lives under
`/workspaces/{workspace_id}/shopify/...` alongside members and invitations, and only the callback
stays at `/shopify/callback`, because the merchant returning from Shopify has no workspace in hand.

### Also fixed

Alembic autogenerate emits `postgresql.JSONB` / `postgresql.ENUM` without importing the dialect,
which fails at runtime rather than at review time — it had bitten three migrations. The import is now
in `alembic/script.py.mako`, so every generated migration has it, with ruff's unused-import rule
waived for that directory.

### Verified

25 OAuth tests covering domain normalisation, five hostile domain shapes, HMAC tampering (edited,
added and missing parameters), state forgery and uniqueness. 5 new end-to-end checks in `make verify`.

### The data layer it feeds (M5)

Three tenant-scoped tables, all with the same FORCE'd row-level security policy — a brand's customer
list is the most sensitive thing this platform will ever hold:

- **`contacts`** — identity, per-channel consent, and denormalised order totals. Consent is tracked
  **per channel** because the law treats email and SMS separately, and it defaults to `unknown`
  rather than `subscribed`: emailing people who never opted in is precisely how a sending domain's
  reputation is destroyed. Order counts are denormalised so segmentation and the predictive models in
  M20 do not aggregate the event table on every query.
- **`events`** — one row per thing a contact did, with `occurred_at` and a JSONB payload. This is the
  timeline the Copywriting Agent reads to personalise.
- **`products`** — needed twice later: the Design Agent fills product blocks from it (M11 FE-4), and
  the validation layer checks AI claims against it (M12 FE-1), which is what stops an invented
  discount reaching a customer.

### Import design: idempotent by construction

A 40,000-record import **will** be interrupted, so re-running it must be free. Everything is
upsert-by-external-id: contacts keyed on `(tenant, email)`, products on `(tenant, shopify_product_id)`,
events on `(tenant, type, external_id)`. Running the import twice produces identical state, and a
test asserts exactly that — second pass, zero new events.

Shopify is treated as the **source of truth**: a re-sync overwrites local values rather than merging,
so a merchant correcting a name in Shopify sees it corrected here rather than silently diverging.

Email addresses are lower-cased on the way in, so `Buyer@Example.com` and `buyer@example.com` are one
person rather than two contacts who each get their own copy of every campaign.

The import runs as a Celery task, not in a request — it makes hundreds of rate-limited calls and can
take minutes. A `ShopifyAuthError` is **not** retried, because a revoked token will not come back;
other errors retry with a delay.

Tests use a fake client returning canned pages rather than a live store, so the logic that matters is
testable with no network, no credentials, and no dependence on one store's contents.

Still to do in M3: the 15-minute incremental sync (FE-5) and the webhook pipeline (M4).

## Phase 1.3b — product UI foundation · 9 Oct 2026

**Goal:** stop building features into a developer dashboard.

Inserted at Ahsan's request after he pointed out the UI looked temporary. He was right: what existed
was a diagnostic tool — one column of panels named after build phases — and it was never the product.
The timing argument is simple: M6, M9, M10, M13 and M14 each bring several real screens. Built into
throwaway panels, every one gets rebuilt.

### The design decision that shaped it

Klaviyo is a tool you *operate*. Sendox is meant to *propose work and ask for your judgement*. So the
home page leads with **"Waiting on you"** rather than four KPI tiles — the metrics sit below, as a
plain row of figures rather than boxed cards. The user is a merchant owner, not a marketing
specialist; they check in a few times a week to approve and to see whether it made money.

### The system

- **Colour**: warm neutrals rather than the usual cool slate — the rail is `#1c1a17`, a warm
  near-black, and the canvas `#fbfaf7`. A product about a brand's own voice suits warmth better than
  a blue-grey chassis. The accent is a cool cobalt `#2e4ad9`: the contrast between warm ground and
  cool action reads clearly without a neon. Semantic green, amber and rose sit far from cobalt, so
  "needs attention" never looks like "this is a button".
- **Type**: **Archivo** throughout — a grotesque with real tabular figures that holds up at the small
  sizes a data-dense product lives at. IBM Plex Mono appears only where a value genuinely is data:
  store domains, identifiers. Not on every small label.
- **Layout**: fixed 240px dark rail carrying the workspace switcher (the most consequential state in
  the app — everything is scoped to it, so it is not buried in a menu), a page header per screen, and
  tables as the primary surface.

Three rules that kept it disciplined: tables, not cards, unless something genuinely is a separate
object; the accent is only ever action or active state, never decoration; and an empty screen always
carries the action that fills it.

### What moved

`/` is now the merchant's home, with `/brand`, `/contacts`, `/settings` and placeholder
`/campaigns`, `/flows`. The developer dashboard moved intact to **`/dev`**, and is deliberately
reachable without signing in — it is how you check whether the platform is up, which matters most
when it is not.

Signed-out visitors get a two-panel sign-in screen rather than an empty shell. A navigation rail full
of links you cannot use is worse than no rail.

One naming collision to watch: shadcn installs into `src/components/ui/`, which collided with the
existing `src/components/ui.tsx`. The old file became `dev-ui.tsx`, and the dev panels still use it —
they keep their utilitarian look on purpose.

## UI pass two — removing what dated it · 12 Oct 2026

Ahsan's note: *"modern design philosophy, not a software from 2016"*. Fair. The first pass was
correct but austere — a 1px border around every object, 8px corners everywhere, 14px headings and
tight rows. That combination is exactly what dates an interface, and it is what enterprise tools
looked like a decade ago.

What changed, and why each one:

- **Borders became space and elevation.** A `.panel` surface carries a soft two-layer shadow instead
  of a hairline outline. Borders survive only in tables, where a column edge genuinely carries
  meaning. Separation by whitespace reads as confidence; separation by outline reads as caution.
- **One radius became three.** `--radius` is now 14px for panels, 8px for controls, full for pills.
  A button and a page panel are not the same kind of object, so they should not share a corner —
  one radius stamped on everything is a tell.
- **Figures got bigger.** A number someone came here to read should not be set at the same size as
  the label explaining it. Page titles went to 28px, figures to 36px.
- **Rows breathe and respond.** Table rows gained height, lost their per-row rule, and gained a
  hover state. Density is not the same thing as cramped.
- **The rail widened** from 240 to 272px with larger hit areas and rounded-xl active pills.

What deliberately did **not** change: the warm neutrals, the cobalt accent, Archivo, "Waiting on
you" as the hero, and figures-rather-than-cards. Those were choices about this product, not
artefacts of a dated style.

## Fixture storefront for end-to-end tests · 12 Oct 2026

The two worst crawler bugs so far — a sitemap query string defeating a suffix check, and boilerplate
that made every chunk score highly while returning the cart — were both invisible to canned-page
tests. They only appear when something crawls a whole site.

So `tests/fixtures/storefront` is a small brand with an About page, six written product descriptions
and a shipping policy, roughly 900 words of actual voice wrapped in the chrome a Shopify theme
produces. A test serves it over HTTP on a random port and crawls it exactly like a real store.

This is **test infrastructure, not seeded product data**. It makes the crawler's behaviour provable
in CI without depending on one development store's contents — and it gives the AI agents something
with real voice to be judged against, which Shopify's demo products cannot do.

## The redesign, and the bug hiding underneath it · 12 Oct 2026

The brief was blunt: the UI still looked like a 2005 SaaS, and the earlier "deliberate choices" were
overruled. Six steps were asked for, and one of them found a bug that had been there for days.

### The font was never loading

The previous entry claims a type system. It did not exist on screen. `shadcn init` had appended
`--font-sans: var(--font-sans)` to `globals.css` *after* the line that defined it, which is a
circular reference; CSS discards the whole declaration and falls back to the browser default, which
is Times New Roman. Every screenshot in this project up to today was set in a serif.

What is worth recording is **how it went unnoticed**. The check made at the time was "are the font
files being requested?" — they were, so the font was declared working. That check cannot fail in a
way that reveals this bug: the files load fine, the `font-family` that would use them is invalid.
The only check that catches it is reading `getComputedStyle(document.body).fontFamily` out of a real
browser, which is now what `apps/web/scripts/shoot.mjs` does on every run, alongside measuring
whether the navigation rail actually reaches the bottom of the viewport. Verifying a proxy for the
thing is not verifying the thing.

### Where the tokens come from now

Colour is generated rather than chosen: `ui-ux-pro-max` with `--design-system --persist`, saved to
`design-system/sendox/MASTER.md`. The first query, phrased broadly, returned Glassmorphism with a
"Hero + Features + CTA" structure and an orange call to action — a landing-page answer to a
dashboard question. A narrower query returned **Minimalism & Swiss Style**, which the tool's own
notes describe as suited to enterprise apps and dashboards. The second answer was taken, and the
first was recorded as a mismatch rather than quietly dropped.

One instruction overrode the tool: it recommended Plus Jakarta Sans, and the typeface was specified
as Inter or Geist. Geist was used. A design system is advice, not an authority.

### Two design systems in one app

The more serious finding came from looking at the Settings screenshot rather than at the diff. Its
buttons were black, not the palette's blue — because `components/dev-ui.tsx` had quietly become a
second design system. It was written as throwaway chrome for the `/dev` page, drifted into Settings
and Brand, and carried a hardcoded `zinc`/`sky`/`rose`/`violet` palette with it. Roughly 140 colour
classes across nine files answered to nothing.

That is a design problem and a correctness problem at once: a colour scheme that only reaches half
the product is not a colour scheme. Every one of those classes now reads a token.

### Colour schemes you can try on

Rather than argue about a palette in the abstract, the rail carries a palette icon that switches
between five complete schemes — Swiss Blue (the generated default), Graphite, Indigo, Teal and
Midnight. The four alternatives come from `ui-ux-pro-max --domain color`, not from taste, with two
documented departures: primaries stepped darker where white text fell below 4.5:1, and the dark
rail's active tint lightened because the source row chose its accent against white.

The mechanism is deliberately small. The scheme lives in one attribute on `<html>`; the CSS reads
it; React reads that attribute through `useSyncExternalStore` instead of keeping its own copy, so
there is no second source of truth to drift. An inline script in the document head applies the
remembered choice before first paint, so the page never flashes the default on its way to yours.

### What the screenshots found that the build did not

Three bugs survived a clean `pnpm build` and were only visible in a picture:

- The scheme menu was **clipped at the rail's edge**, because `overflow-y-auto` on the rail made it
  a clipping context. The scroll moved to the navigation list, which is the part that can actually
  grow; the rail itself now lets its popovers escape.
- Three colour squares in a rounded pill **read as an iOS toggle switch** — a different control with
  a different meaning. They are now three discs.
- Next's development badge sits in the bottom-left corner, which is exactly where the rail keeps the
  account row and the new picker. It was not merely ugly: it **swallowed the clicks**, which is how
  it was found — Playwright reported `<nextjs-portal> intercepts pointer events`.

### A dev-only error that covered the whole app

Chasing that click failure surfaced something worse. Every route was logging *"Could not validate
that a segment in your UI has instant navigation"*, and the resulting error overlay covered the
page. `cacheComponents` and `partialPrefetching` exist to prerender a static shell per route, and
nothing here has one: every page is a `"use client"` module whose content arrives from a polled API
call behind a session cookie, so each segment was dropped from the render.

The documented per-segment escape, `export const instant = false`, was tried and rejected by Next
itself — it is a server-only route config and refuses to live in a client module. So both flags are
off, with the reasoning written into `next.config.ts` next to them, and the real fix named: give the
pages server-rendered shells worth prefetching.

### Two of the six requested tools do not exist

The brief named six skills. Only `ui-ux-pro-max` and `frontend-design` are installed;
`taste-skill`, `minimalist-skill`, `redesign-skill` and `impeccable` are not. The audit and critique
steps were therefore done by hand and by reading screenshots, and are reported as such. Claiming a
tool ran when it did not would make every other claim in this log worth less.

## Phase 1.4 (M6): asking the brand, and showing it what we read · 12 Oct 2026

The crawler has worked for days. What did not exist was any way to see what it had taken.

### The half that was missing

Crawled pages went straight into the vector store as embeddings. The only window onto what the AI
had learned was `/shopify/knowledge`, which runs a similarity search and returns 400-character
fragments. That is a reasonable thing to have, and it is the wrong instrument for the job the exit
criterion describes: a search can only return pages it has already judged relevant, so it can never
surface the page that should **not** have been learned from. The failure mode it hides is exactly
the one that matters — a theme's demo copy, a half-finished draft, a supplier's boilerplate sitting
in the knowledge base looking like brand voice.

So pages now land in Postgres before anything is embedded, and `/brand/pages` lists all of them with
word counts, images and the full extracted text. The text shown is what the chunker sees: furniture
already stripped, no markup. If it reads wrong on screen, the knowledge base is wrong.

### Excluding is not deleting

A merchant can mark a page as unrepresentative. Three decisions sit inside that one button:

- The row stays visible and dimmed rather than disappearing, because a decision you cannot see is a
  decision you cannot reverse.
- The exclusion survives the next crawl. `record_pages` updates rows in place rather than deleting
  and reinserting, so the merchant's judgement outlives the next time the site changes.
- The response says `reindex_required: true` and the UI says so in plain words. Nothing already
  embedded is forgotten until a re-index, because un-embedding is not something the vector store can
  do halfway, and claiming otherwise would be a lie the merchant could not check.

### Two kinds of knowledge, two tables

`brand_profiles` is what the merchant said: five questions, short and authoritative. `brand_pages`
is what we read: long, noisy, provisional. They are separate tables because they fail differently
and because precedence matters — when the storefront and the owner disagree about who the audience
is, the owner wins.

Tone is a closed list rather than free text, because it is fed to a prompt and "warm" and "friendly
but not casual" produce different copy from the same intent. The nuance goes in a free-text field
next to it, where it is read as guidance rather than as a switch. Each tone is shown with a sample
sentence, because the adjective alone does not tell a merchant which one writes the emails they
want.

### The bug the screenshots found

The wizard saves one step at a time, so a partial payload is the normal case: an absent field means
"not in this request", an empty string means "clear it". That part was tested and worked.

What was not caught until Playwright walked all five steps: answering the three **required**
questions flipped the panel to the completion summary, and questions four and five were never asked.
`is_complete` describes what the generator needs, not whether the merchant has finished the
walk-through, and the component had conflated the two. The test suite could not see it because the
API was behaving correctly the whole time.

### Images, and why theme markup makes that hard

The crawler now extracts images. Shopify themes defeat the naive version in four ways, and the
fixture storefront grew one of each: a protocol-relative logo (`//cdn.shopify.com/...`), a
lazy-loaded hero whose `src` is a base64 placeholder and whose real image is in `data-src`, the same
photograph listed twice at different widths, and a tracking pixel. Dedupe is by path rather than URL
because the width lives in the query string.

The logo is guessed from the home page's first image. It is wrong perhaps a third of the time, which
is why it is only written when the field is empty: a merchant who corrects it must not have that
undone by the next crawl. A guess you can correct is a much easier thing to ask for than a blank
field you must fill.

### Using the design skills, and one that declined

`taste-skill`, `minimalist-skill` and `redesign-skill` turned out to have been downloaded already,
sitting in `.agents/skills/` where Claude Code does not look. Moving them to `.claude/skills/` made
them real. `impeccable` is not installed and is not in any marketplace that could be checked, so it
stays missing rather than being replaced by a guess at a repository name.

Invoking the taste skill on this screen produced the most useful possible answer: its own scope
section rules out dashboards, dense product UI and multi-step wizards, which is exactly what this
is. So its aesthetic direction was not applied. What was taken from it: labels above inputs rather
than placeholder-as-label, helper text in the markup, errors beside the control rather than at the
top of a page already scrolled past, a loading skeleton shaped like the thing it is loading, and a
contrast check on every button.

## The approved design, applied · 19 Nov 2026

`Sendox-Frontend-Inspo.html` landed in the repo root: the design the product is meant to look
like. It is not a stylesheet — it is a 4 MB self-unpacking bundle holding ten screens
(dashboard, strategy, message review, brand onboarding, contacts, campaign builder, flows,
copilot, insights, login), each one itself a nested bundle of markup plus Inter in seven
subsets. The values below were read off that markup rather than guessed from a screenshot.

### What the design actually specifies

| | Design | What we had |
|---|---|---|
| Ground | `#F8FAFC`, cards `#FFFFFF` on a `#E2E8F0` hairline, 12px | `#020617` Midnight, 8px |
| Accent | indigo `#4F46E5`, link/active `#4338CA`, tint `#EEF2FF` | green `#22C55E` |
| Rail | **white**, 240px, held by its right edge | dark slab, 272px |
| Type | Inter, 14px base, h1 26/700 at −0.02em | Geist |
| Controls | 40px tall on a darker `#CBD5E1` edge | ~36px, hairline ring |
| Elevation | none anywhere | none (dark), faint lift (light schemes) |

The migration was mostly cheap because of a decision made back in 1.3b: every component already
reads custom properties, with no hardcoded palette classes anywhere. Swapping `:root` moved the
whole product at once. What cost real work was the structure the tokens cannot carry — the rail
turning white, the top bar appearing, figures becoming bordered tiles.

### Two decisions, both taken deliberately

**The scheme picker is gone.** Five switchable palettes made sense while the look was still an
open question; an approved design closes it. `lib/schemes.ts`, `scheme-picker.tsx`, the four
alternate `:root[data-scheme]` blocks and the pre-hydration script that applied a stored choice
are all deleted. Nothing now runs before first paint, because there is nothing left to restore.

**Chrome without a feature behind it was left out.** The design's top bar carries a search field
and a notifications bell with "3 unread"; the rail carries an AI Copilot card and links to
Strategy and Insights. Search spans contacts, campaigns and flows — two of which are R2 modules.
The copilot is R4. Rendering those as inert decoration would make the demo read as further along
than it is, and would teach anyone using it that the rail cannot be trusted. The bar carries the
account; the rail carries the five screens that exist and a card saying plainly what is coming.
The slots are in the design and the code is laid out for them, so they cost a component each
when the modules land.

### Smaller things found while doing it

- **`bg-positive/10 text-positive` does not survive a light ground.** A 10% tint of `#16A34A` on
  white leaves 11px text around 2.5:1. The design never does this: its badges are solid tonal
  pairs — `#DCFCE7` behind `#166534` — so every badge, pill and notice now uses an explicit
  `-soft`/`-soft-foreground` token pair rather than an opacity of the status colour.
- **`hover:brightness-110` on indigo washes it grey.** Primary buttons now darken to `#4338CA`
  and press to `#3730A3`, which is what the design's own link colours do.
- **The Shopify panel had no surface of its own.** On the dark canvas an unbordered block read as
  part of the page; on white, surrounded by cards, it read as a section that had failed to
  render. It is a panel now.
- **The connect form put its hint inside the field's own column**, which pushed the submit button
  a line below the input it submits. Label above, hint below the whole row.
- `docs/screenshots/` now has `inspo3-*` frames for every screen, taken by `apps/web/scripts/shoot.mjs`,
  which no longer drives the (deleted) picker and instead asserts the design's own measurements:
  Inter, 14px base, `--canvas: #f8fafc`, `--primary: #4f46e5`, a 240px rail.

`docs/status-page.html` is deliberately untouched. It is a standalone status document with its
own identity, not a product screen.

---

## Phases 1.6 and 1.7 (M8, M10): the pipeline, and the first email · 19 Nov 2026

The brand knowledge has existed since 1.5. What did not exist was anything that used it.
These two phases are the pipeline that turns it into a prompt, and the agent that writes
from it.

### M8 — retrieval, assembly, budget, log

Four modules, each of which exists to refuse something.

**`services/prompts.py` — the template library.** Every prompt in the product is built here
and nowhere else, and each one carries an `id` and a `version` that are written into the log.
Templates declare their slots; rendering without one raises rather than quietly emitting the
literal `{brand_context}` into a prompt, which a model will cheerfully try to interpret.
Personalisation tokens share the brace syntax and must survive rendering intact, so only
declared slots are substituted — there is a test for exactly that.

**`services/retrieval.py` — the similarity floor.** Chroma returns `n_results` rows however
bad they are. Ask a thin knowledge base for five chunks and you get five, ranked, and the
returns policy ends up cited as evidence of brand voice. Everything under 0.32 cosine is
dropped, and results are capped at two per source so one verbose About page cannot crowd out
the catalogue. "Retrieved nothing" and "retrieved nothing *useful*" are recorded separately,
because they need different fixes.

**`services/prompt_assembly.py` — the budget.** 12,000 tokens, chosen for cost rather than
capacity. When it is exceeded the lowest-ranked retrieved chunk is dropped and the prompt is
re-rendered, repeatedly; what is never trimmed is the brand's rules, the brief or the output
schema, because a silently truncated instruction produces output that looks fine and is
answering a different question. If those alone do not fit, that raises.

**`models/prompt_log.py` — the record.** Written and committed *before* the model is called,
so a crash, a timeout or an outage leaves a row saying what was attempted. Logging on success
would record everything except the failures.

### M10 — the Copywriting Agent

Three decisions worth naming.

**The retrieval query is not the brief.** Searching the knowledge base for "write a campaign
about the winter range" retrieves whatever page happens to use the words "write" and
"campaign". The query is built from the *subject* — the goal, the products named, the brand's
own vocabulary. It is four lines of code and it is the biggest quality difference in the
pipeline.

**Products are facts, not retrieved text.** Prices and titles come from the Shopify tables
straight into the prompt. A price that has been through an embedding and come back as the
nearest chunk is a price you cannot trust.

**The fallback is part of the token syntax.** `{first_name|there}`, never `{first_name}`. The
failure this prevents is the classic one: a merchant writes "Hi {first_name}," the import has
no name for a third of the list, and a third of the list gets "Hi ,". Making the broken form
inexpressible is cheaper than validating against it. FR9.4 names `{last_product_viewed}` as an
example and it is deliberately **not** offered: browse events arrive with M4 in R2, and a token
that always resolves to its fallback produces generic email that looks personalised.

### The bug that cost the afternoon

The first live run died on this:

```
sqlalchemy.orm.exc.StaleDataError: UPDATE statement on table 'prompt_logs'
expected to update 1 row(s); 0 were matched.
```

On a row that was plainly in the table. The cause is the interaction between two decisions
that are each correct alone. `tenant_session` sets the app role with `SET LOCAL ROLE` and the
tenant with `set_config(..., is_local=true)` — both **transaction**-scoped, deliberately, so a
pooled connection cannot carry one request's context into the next. And the prompt log is
committed early, on purpose, so a crash cannot lose the record of the attempt.

But committing ends the transaction, which drops the role *and* the tenant. Every subsequent
write in that session then failed its own RLS policy, matched zero rows, and SQLAlchemy
reported it as stale data.

`db.checkpoint(session, settings)` commits and immediately reasserts both. Every commit in
`services/generation.py` goes through it, and `tests/test_db_checkpoint.py` pins all four
behaviours — including a test asserting that a *plain* commit still loses the context, so
nobody "simplifies" the helper away.

### Three more things the first real generation found

Running it against a seeded Northpeak catalogue rather than a unit test turned up three
defects that no test would have caught, because each was a wrong assumption rather than a
wrong branch:

- **Every chunk looked like the same document.** `_source_of` fell back to the metadata key
  `source`, which the chunker sets to the literal `"storefront"` — a provenance *class*, not an
  identity. The per-source cap therefore collapsed every result to one chunk, and the citation
  shown to the model was the useless word "storefront". It reads `source_url` now.
- **The token estimate was 19% low**, not high as its own docstring claimed: 1,661 estimated
  against 2,044 actual. The "four characters per token" rule is for prose, and these prompts
  are headings, JSON and bullet lists, which tokenise far denser. Measured at 2.84 chars/token
  on real generations; the divisor is 2.8 and the next run estimated 2,099 against 2,070 actual.
- **A correct citation was flagged as a hallucination.** The check only knew product titles, so
  an email citing the About page — which is exactly where brand voice comes from — was warned
  about. A warning that fires on correct behaviour trains people to ignore warnings.

### What it actually writes

Given four products, two storefront pages and the brief "the first cold snap has arrived,
write to people who have never bought from us", with no examples of the brand's writing beyond
its own About page:

> **Why we print the hydrostatic head on every shell**
> We publish the hydrostatic head of every shell because it's the only honest way to compare
> waterproofs, and most brands won't print it. Every seam on every waterproof garment we make
> is taped, because an untaped seam is a hole you paid for.

Five subjects, sources naming the two pages and the product, and `notes` explaining what it
declined to say: *"No discount, deadline, or stock information was given, so none is
mentioned."* Zero warnings. 12.7 seconds, 2,070 tokens in, 883 out.

### The screen

`/messages` follows the approved design's review screen — queue, preview, rail — with one
substitution: where the design shows a quality score and an Approve button, this shows the
checks we can actually make and **no approve button at all**. Scoring is M12 and approving
leads to a send pipeline that does not exist; a button that cannot do its job is worse than
its absence. The prompt panel is not in the design and is the M8 exit criterion made
reachable: system prompt, assembled prompt, raw reply, retrieval scores with real source URLs,
what was trimmed, and the estimate beside the actual token count.

---

## Phase 1.8 (M11): the Design Agent, and four things the first render got wrong · 27 Nov 2026

M8 built the pipeline and M10 wrote the words. Neither produced an email — a
`Message` row is five strings and a CTA, and an inbox needs HTML. This phase is
the part that makes it an email: a layout library, the agent that picks from it,
the brand's styling, the product blocks, and a preview pane at two real widths.

### Three layouts, not fifteen

FE-1 asks for twelve to fifteen pre-built MJML layouts and BUILD-PLAN narrows
1.8 to three. That narrowing is the right one and worth defending rather than
apologising for: a layout earns its place by being a different *shape*, and
there are only three shapes the copy can fill — **no products**
(`announcement`), **one product** (`single-product`), **several**
(`product-showcase`). A fourth would be a restyling of one of those, and
restylings are what the brand's own colours already supply. Twelve layouts
before one of them has been through a real inbox is a design exercise.

Layouts are versioned like prompt templates and for the same reason. When an
email renders wrong the question is which layout at which version produced it,
and the stored render answers it.

### The agent chooses the shape; code writes the markup

It would work to ask the model for MJML directly. That is the problem — it
would *mostly* work, and nothing downstream could tell a deliberate design from
a hallucinated tag. So the model returns a layout id and a list of product
titles, a choice between three known-good shapes, and `email_layouts` builds
the markup under test. Judgement is applied where judgement helps and withheld
where it only adds risk.

There is always a layout. A missing key, a timeout, a model naming a fourth
layout — none of them may leave a draft unrenderable, because the rule that
would have chosen is three lines and reads the same signal the agent does: how
many products the copy's own `sources` list names. `fallback_layout` is not
error handling, it is the default the agent improves on, and the render records
which of the two decided — `agent`, `rule`, or `merchant` when it was overridden
by hand.

### Styling is computed where it can be wrong

Two decisions in `email_styling` exist because the obvious version has a bug in
it.

**The button's label colour is computed, not chosen.** A merchant sets a pale
brand colour, a hardcoded white label on it is invisible, and they cannot fix it
because they were never offered the choice. So it is whichever of white or the
product's near-black has more contrast, the ratio is stored, and a colour
nothing reads on is reported rather than quietly replaced — substituting a
different colour would mean the merchant's brand colour is not their brand
colour, which is not ours to decide.

**No web fonts.** Outlook renders with Word and ignores `@font-face`; Gmail
strips it. A layout that loads Inter from a CDN looks right in the preview pane
and falls back to Times New Roman in a third of real inboxes — the worst
outcome, because the person approving it never sees that version. The stack
names Inter first for clients that already have it and real system fonts after,
which is as far as email typography honestly goes.

### What the first real render found

Four defects, and none of them was a wrong branch. Each was an assumption that
only looked wrong once a real catalogue, a real brand colour and a real model
were on the other end.

- **The product grid was misaligned with the rest of the email.** The grid
  section used a 16px gutter while every other section used 24px, so product
  titles sat ten pixels left of the paragraph above them. Invisible in the MJML,
  obvious in a screenshot, and worse on a phone where the columns stack and the
  mismatch runs down the whole message. The column now carries half the gutter
  and the section the other half.
- **Stacked product cards ran into each other.** With no bottom padding on the
  column, the next card's image began directly under the previous card's link.
  Three products read as one list.
- **The main button had nowhere to go.** The copywriter's schema allows a null
  CTA URL and returns null whenever the brand context holds no link — which is
  most of the time, because the crawler stores page *text*, not a map of
  destinations. The email's main call to action rendered as plain text. Nothing
  here invents a URL: `cta_destination` falls back to the first product block's
  URL, then to the storefront root, both built from the connected store's own
  domain and therefore unable to 404. What it will not do is guess
  `/collections/winter` from the copy, which is the broken link that looks fine
  in every preview. The substitution is a warning, not a secret.
- **The hook was being set as the headline.** The copywriter's own schema asks
  the hook for "one or two sentences that earn the next line", so it is prose,
  and prose at 24px bold is three lines of shouting where a headline belongs.
  The subject is the right text for it — already written to be the one line that
  makes someone open, already capped at 60 characters, and echoing it at the top
  is what almost every marketing email does. The hook moved to where it reads as
  what it is: the opening paragraph.

A fifth defect belongs to M10 and was fixed there. The agent kept writing
`{first_name|there}` at the start of a sentence, which renders as *"there, it's
turned cold"* for everyone whose name is not on file — most of the list.
`email.copy` is at v2 with a rule about where a token may sit. The next run
opened "Morning there. It's turned cold."

### Testing an email without an inbox

The exit criterion is "HTML renders correctly in Gmail and Apple Mail", and no
test can assert that. What a test can do is prove the things those clients
actually depend on, and `test_email_design.py` does: every layout compiles with
zero MJML errors, the output lays out with tables rather than flex, critical
styling is inline because Gmail strips `<style>` in some views, every `<img>`
carries alt text because Outlook blocks images by default, the body stays under
Gmail's ~102KB clip threshold — past which the footer, and the unsubscribe link
in it, disappears — and every layout ends with that link.

The rest is pure and needs nothing booted: copy containing `<b>` is escaped
rather than injected, a `javascript:` URL the model invented is dropped instead
of compiled into something clickable, a relative URL is dropped too because an
email has no base to resolve it against, and a product layout handed no products
falls back rather than rendering an empty hero.

What the tests cannot judge is whether it *looks* right. Screenshots of all
three layouts at 600px and 390px are the record of that, and they are what found
two of the four defects above.

### The screen

`/messages` gains a second tab. "Copy" is the words laid out for reading;
"Email" is the compiled HTML in a sandboxed iframe at 600px or 390px — the body
width every layout is built to, and a phone. Two real cases rather than a
slider, because a toggle between two things gets used and a slider gets dragged
once.

The frame is sandboxed with no permissions at all, which is the point: the
markup is built from model output and a merchant's catalogue and this pane is
where somebody looks at it *before* deciding it is safe. A sandboxed frame
cannot report its own height, and removing the sandbox to find out would mean
running unreviewed markup with access to the dashboard, so the frame is a fixed
height that scrolls and says so — an email cut off mid-sentence with no
explanation reads as a bug in the email.

The rail gains the layout: which one, who chose it, the agent's one-sentence
reason, its confidence, the product blocks it filled, the brand colour with
whether it was the merchant's or our default, and the contrast on the button.
Rebuilding with a different layout writes a new numbered version and keeps the
old one, because an email you regenerate on demand is not the email you
approved. The render's warnings join the copy's in one Checks panel: they are
found at different moments by different agents, but a person reviewing a draft
has one question, and splitting the answer across two panels buries half of it.

Still no approve button. Validation is M12 and sending is M16.

---

## Phase 1.9 (M12): the thing that says no · 27 Nov 2026

Everything before this makes an email better. This decides whether it may be
sent, and it is the first module with the authority to stop one.

The exit criterion is "a deliberately hallucinated claim gets blocked", and the
harder half of it is the half nobody writes down: an honest email must *not* be
blocked. A checker with false positives gets turned off, and a merchant who has
turned the safety net off sends the bad one by hand. Both halves are in the
test file and both were wrong on the first real run.

### The claim check, in two layers

A regex pass finds the claims whose *shape* gives them away — money,
percentages off, stock counts, deadlines — and a model pass extracts the ones
with no shape: a specification, a statement about how the business operates, a
comparison. Both feed one verifier.

The regex layer is not a degraded mode. It catches exactly the category of
claim that costs a merchant money, and it catches it with no network call,
which means it cannot be unavailable at the moment it matters.

The model **extracts**; code **decides**. Asking a model "is this email
truthful?" asks it to grade its own homework with nothing to grade against.
Asking it "what factual claims does this text make?" is reading comprehension,
which it is good at, and leaves the verdict to a comparison against the Shopify
tables — the only place the truth lives.

An unverifiable claim is a **blocker**, not a warning. There is no discount
table, no deadline table and no inventory table in this system. "20% off until
Sunday" is not *probably* wrong; it is unsupported by anything, and the cost of
being wrong is a merchant honouring a price they never set. Severity here is
about consequence, not confidence.

And validation that could not run is not validation. If the extractor cannot
reach the model, that is its own blocker and the verdict is `incomplete`.
Reporting a clean result on an email whose main check was skipped is the single
most dangerous thing this module could do.

### Five defects, all from one run against a seeded store

The first live validation blocked the *honest* email with eleven findings. Each
cause was a different wrong assumption.

- **Exact substring matching flagged every true sentence.** The verifier asked
  whether the brand's data contained the claim's exact text. An email restating
  the About page paraphrases it, so only copy-paste passed: "We make technical
  outdoor clothing for British hill weather" was reported as unsourced against
  a page reading "Northpeak Outdoor makes technical outdoor clothing for
  British hill weather." Matching is now on content words with crude stemming
  at a 0.7 ratio — **with every number required to agree exactly**, which is
  the gate that does the real work. "20,000mm" and "2,000mm" share every word,
  and collapsing them is precisely what this module exists to prevent.
- **Matching per page made the check a rubber stamp**, so it matches per
  sentence — and per clause, splitting on `because`, because one sentence can
  carry a positive claim and a negative one. "We print the head of every shell
  we make, because most brands will not" was being read as a single negated
  unit, so its positive half supported nothing.
- **`20,000mm` was being read as two tokens and one wrong number.** The
  thousands-separator pattern ended in `\b`, and in `20,000mm` there is no
  boundary between the last `0` and the `m`, so the comma survived and became a
  space. Worse, number normalisation trimmed trailing zeros to make `420.00`
  equal `420` — which turned `20000` into `2`, making the two hydrostatic-head
  claims identical. The code written to prevent the collapse was causing it.
- **"Free delivery over 50 GBP" was blocked as an invented price.** The shape
  pass reads every money amount as a product price, and checked 50 against the
  catalogue, where it is not. True, and irrelevant — nobody claimed 50 GBP was
  the price of anything. Money preceded by a threshold word is now left to the
  model layer, which reads the sentence and classifies it as shipping.
- **Eleven findings for six problems.** Both layers see the same text, so
  "30% off" from the shape pass sat inside "Take 30% off the Ridgeline Parka
  this week" from the model. Nested claims are now collapsed: same kind keeps
  the shorter text, because it is the tighter quote to show a person; different
  kinds keep the longer one, because it is the reading that saw the context.

Afterwards, the same honest email: **one** warning, confidence 0.95, verdict
`review`, approvable. The same email with a planted lie — a 30% discount, a
£199 price, "ends Sunday", "only 2 left" — four blockers naming each invention,
verdict `blocked`, and the approve endpoint answering 409.

What the matcher still cannot do is entailment. It confirms the brand's own
material is about the same thing, with the same numbers, in the same polarity.
A claim that misstates a relationship between things the brand does say can
pass, which is one reason the verdict is `review` rather than `send`.

### Spam, and the mistake every version of this makes

A lexicon that flags "free shipping" is useless to a store that offers free
shipping — and worse than useless, because the merchant learns the checker is
wrong about their business. Every hit is cross-referenced against the brand's
own crawled copy, and a phrase the brand itself uses is downgraded to a note
that says so and costs nothing in the score.

Structure is weighed above vocabulary, because filters weigh it above
vocabulary and because shouting and punctuation can be measured exactly rather
than guessed at. The compliance half — profanity, medical, financial and
quantified health claims — is short and absolute: a long list of sensitive
topics assembled by guesswork fires on a brand that sells first-aid kits, and a
compliance check nobody trusts is one nobody keeps.

### Scoring something that has no natural scale

The brand-voice score is a cosine similarity, and a cosine similarity between
two English texts is somewhere around 0.3 and 0.6 for almost any pair. Picking
0.45 as the pass mark would be inventing a threshold and then defending it.

So the brand's own pages are measured against each other first, and the email
is judged relative to *that*. A company with a tight voice scores high against
itself and gets a strict test; a company whose pages were written by four
people over six years gets a lenient one, which is correct — there is no single
voice there to miss. On the seeded store the baseline came out at 0.64 and the
email at 0.76, which is the shape you want: the agent writing from the brand's
own pages sounds more like them than they consistently sound like themselves.

Voice is never a blocker. Being off-voice is a judgement, it is sometimes
deliberate, and no customer is harmed by a flat email. Blocking on it would put
a cosine distance in charge of what a brand may say.

### Confidence, and what it is not

Three scores, weighted: claims 0.5, voice 0.3, spam 0.2. The weights are the
product's opinion about which failure costs most — a false claim costs money, a
flat voice loses a customer slowly, a spam word costs delivery and is the
easiest to fix — and they are shown in the UI broken down rather than as one
number, because one number invites "the AI said 0.72" and the breakdown invites
"the voice score is low, and here is why".

It is reported, never acted on alone. A confidence of 0.9 with one blocker is
still blocked. A single score that its own components could override would be a
score nobody could reason about.

### Who decides

Validation never writes `approved`. It produces a verdict, and a verdict is not
a decision. `approve()` refuses when the latest validation is blocked or
incomplete, and that guard lives in the service rather than the router because
it is a rule about the domain: there must be no second path to `approved` that
forgets to check. It refuses for administrators too — the fix is to change the
email, not the permission.

Approving needs ADMIN; writing and rejecting need EDITOR. Producing a draft and
clearing it for the brand's list are different acts, and declining to send has
no blast radius — making people wait for an admin to say no is how bad drafts
get approved.

A validation is numbered and kept, because it is the evidence somebody had in
front of them when they approved. `approvable` is stored rather than recomputed
at read time: the rules will change, and a row that re-derives its own verdict
under today's rules quietly rewrites what yesterday's approver was told.

FE-7, the auto-approve toggle, is deferred rather than built. It is defined over
*trusted flows*; flows are M14 in R2; and an auto-approve switch with nothing to
scope it to is a switch that means "send unreviewed AI output", which is not a
feature.

### The screen

The Checks panel moved to the top of the rail, because it answers the
reviewer's first question and everything below it only matters if the answer is
yes. Findings are blockers first, each with the exact quote at fault — a
reviewer told "a price could not be verified" without being told *which* price
re-reads the whole email, and they will not; they will approve it.

Approve is disabled rather than hidden when the email is blocked, with the
reason beside it. Hiding it would leave somebody hunting for a button and
concluding the feature is broken; a disabled button next to an explanation is
what teaches them what has to change.

Approving marks it ready. Sending still needs M16.

---

## Phase 1.10 (M16): it sends · 27 Nov 2026

R1 is called "It sends". As of today it does. An email was written by the
Copywriting Agent, laid out by the Design Agent, checked by the validation
layer, approved by a person, and delivered to a real inbox from
`hello@sendox.online`, signed with DKIM, passing SPF and DMARC, landing in the
primary tab of a brand-new domain.

### The account, and a region nobody chose

Setting SES up turned out to be the interesting part. The account is inside an
AWS Organization whose Service Control Policy **hard denies SES everywhere
except ap-southeast-2** — `us-east-1` returns an explicit deny, not an empty
result. The region was not a preference to be argued about; it was discovered.
Worth remembering when something SES-shaped fails oddly later: suspect the SCP
before the code.

The application does not use the admin credentials. A scoped `sendox-app` IAM
user can send, read the quota, manage sending identities and touch the
suppression list, and nothing else — verified by checking that it *is* denied
`iam:ListUsers`. The first version of that policy was too narrow and the
domain wizard could not register an identity, which is the right direction to
get it wrong in.

### Authentication: three records, and the one everybody gets wrong

DKIM names carry tokens SES issues per domain, so there is nothing to
template. SPF is **merged** into whatever is already published rather than
added beside it — two `v=spf1` records on one name is a permanent failure in
the specification and strictly worse than having none, because receivers
hard-fail rather than forming no opinion. The `all` mechanism is kept last,
since anything after it is ignored while looking perfectly correct. DMARC
starts at `p=none`, because a brand whose helpdesk and invoicing mail are not
yet aligned would have both rejected by `quarantine` on day one.

The validator reports per record. "Not verified" sends somebody to re-read
five records; "the second CNAME is proxied and SPF is missing the include"
sends them to the two that are wrong. Proxying gets its own detection, because
it is the failure this will hit most and it is invisible to a naive check: an
orange-clouded CNAME is published by Cloudflare as an A record, so the name
resolves, the record exists, and DKIM never verifies. Lookups go to public
resolvers rather than the host's — the job is predicting what Amazon sees, and
a developer behind a caching resolver sees something else.

### The send pipeline

Five guards run before the first email, at planning time, and refuse the whole
run: an approved message, a verified domain, a render, an audience inside the
cap, and enough of today's quota with headroom left for the transactional mail
that shares the account. A half-sent campaign is the worst outcome available —
the merchant cannot tell who received it and cannot safely re-send — so the
run does not start rather than failing a third of the way through.

The audience is written out as `queued` rows before anything dispatches. The
total becomes a fact rather than an estimate, a worker that dies leaves
visibly unfinished rows instead of recipients nobody can name, and
`(run_id, email)` being unique turns a double dispatch into a database error
at the moment it is attempted rather than a complaint a day later.

Consent is filtered inside `plan`, not by the caller. A send path that accepts
an arbitrary list of addresses will eventually be handed one that did not opt
in, and the only defence that survives a new caller is the one inside the
funnel. Proven: a run of three subscribers plus one unsubscribed contact
produced a run of three.

Suppression is not failure. An address the sandbox cannot reach is marked
`suppressed`, the run carries on, and the final state is `sent` with one sent
and two skipped. Counting those as failures makes a run that behaved perfectly
look broken.

The rate limiter is a token bucket in Redis refilled by a Lua script, so the
arithmetic is atomic — the Python version is a read-modify-write race whose
window is exactly where two workers both see the last token. Time comes from
Redis, so a worker with a fast clock cannot mint itself capacity. A refusal
returns *how long to wait*, because identical callers inventing identical
sleeps all wake together and collide again. A Redis that is down lets sends
through deliberately: SES throttling us is a milder failure than a campaign
that silently never goes out.

Pause and stop are different operations with different words. Paused keeps the
queue and resumes; stopped cancels every queued row and cannot be undone — a
run that says `stopped` while still holding rows a worker would pick up is a
run that keeps sending after the button was pressed. Starting needs ADMIN;
pausing and stopping need only EDITOR, because making somebody find an admin
before they can halt a send that is going wrong is how a send that is going
wrong finishes.

### Five bugs, all from running it

None of these would have been found by a fixture.

- **DMARC was uppercased and compared to the mixed-case constant `v=DMARC1`.**
  No correct record could ever match. A zone that was right reported its DMARC
  missing.
- **The proxy-detection branch assumed every answer has `.target`.** `A`
  records have `.address`, so the check crashed exactly when it had something
  useful to say.
- **The check read DNS before refreshing the tokens from SES.** The DKIM record
  names are built from those tokens, so a row that did not hold any produced a
  check containing no DKIM records — which then passed, because `all([])` is
  true, and reported the domain **verified without ever having looked at
  DKIM**. SES is asked first now, and a domain with no tokens can never reach
  `verified`.
- **Pasting a browser URL** registered an SES identity that could never verify,
  with no error explaining why.
- **M12 blocked an honest email over a turn of phrase.** The extractor labelled
  "so what you see is what it costs" a `price` claim; there is no figure in it,
  so the catalogue comparison dutifully reported that a price nobody quoted was
  not in the price list. A price claim with no number is now checked against
  the brand's own words and is a warning rather than a blocker: a blocker is
  for a checkable fact that failed, not for a sentence with nothing checkable
  in it.

One thing M12 blocked that it was *right* to block, on the way: the agent
wrote "60 days to send anything back if it's not right" where the Delivery
page says "Returns are accepted for 60 days on unworn items". That is a
materially broader promise than the brand makes, and nobody had to notice it.

### Where this leaves R1

Still in the SES sandbox: 200 a day, one a second, verified recipients only.
Production access is a request with a day's turnaround and is the only thing
between this and a real list.

M18 bounce handling is what remains before 1.13 runs the money path end to
end. It has somewhere to attach: the `sendox-prototype` configuration set
exists, every send records its SES message id, and `delivered`, `bounced` and
`complained` are already in the status enum waiting for the SNS receiver to
write them.

---

## Phase 1.11 — M17: who opened it, and what they clicked

Two tables, two public endpoints, and three decisions that mattered more than
the counting.

### The token has to carry the workspace

Every tenant-scoped table in this database is under FORCE'd row-level
security, and the caller here is Gmail's image proxy: no cookie, no header, no
session. There is no context to set, so the insert cannot be legal.

The token therefore names the workspace as well as the send, under an HMAC
over both. The endpoint trusts nothing it was handed, verifies the signature,
and opens a tenant session only for the workspace the signature proves. A
forged pairing — one workspace's send id re-signed under another workspace's
id — produces a valid signature over a row that does not exist, and the
lookup then happens inside the claimed tenant's context where RLS makes it
invisible. Nothing is written. That is a test, not a hope.

The key is derived from the master secret with its own HKDF `info`, so a
tracking token can never be used to probe a Shopify token's key.

### The redirect must not be able to take a destination

A tracking redirect that reads its target from the request is an open
redirect. On a domain whose SPF, DKIM and DMARC we spent phase 1.10 getting
right, that is a phishing page carrying the brand's own signature — the exact
asset the previous phase existed to protect.

So the click URL carries a small integer and `tracked_links` turns it into a
URL. There is no request shape that reaches a host a merchant did not type
into their own email, which is a stronger claim than any amount of validating
a URL parameter. The tests try `?url=`, `?u=`, `?redirect=`, a URL in the
path segment and a percent-encoded one in the token position; all five are a
404 with no `Location` header.

### An open is not a person

Apple's Mail Privacy Protection fetches every image on delivery. So does
Gmail's proxy, Outlook's SafeLinks scanner, and every corporate mail filter.
A system that counts those as opens reports a number inflated by a factor
that depends on which mail clients this particular audience happens to use —
so two identical campaigns report differently, which makes the figure worse
than having none.

Those fetches are recorded, because they are evidence the mail arrived, and
flagged `machine` at write time from the user agent. `openers` and `clickers`
count people; `opens` and `clicks` count events; `machine_opens` is its own
line in the UI with a sentence explaining what it is. Click-to-open is
reported beside the other two because it is the one rate the inflation
cancels out of.

### Smaller things that are still decisions

- **The unsubscribe link is never rewritten.** RFC 8058 one-click needs a
  directly actionable target, and putting the link a recipient uses when they
  are already annoyed behind a redirect that can fail is how a sender
  collects complaints instead of unsubscribes.
- **The pixel never fails.** It returns its GIF with a 200 for a garbage
  token, a deleted workspace or a dead database. A broken-image icon in a
  customer's inbox is worse than a lost open, and a wall of 500s to Gmail's
  proxy is a deliverability signal of its own. It also means the endpoint
  cannot be used to find out which tokens are real.
- **The plain-text part is left alone**, and the undercount is deliberate: a
  tracking URL in plain text is unreadable, and mangling the fallback part to
  recover a few clicks is the wrong trade.
- **The link set is loaded once per batch**, not per recipient. Only the token
  differs between two recipients' copies, and a query per email would put 50
  round trips in front of 50 sends.
- **Addresses are truncated to a /24 or /48** before storage. `X-Forwarded-For`
  is caller-controlled, so it is parsed as an address and discarded if it is
  not one — it must never land in the database as free text.
- **The paths carry no version.** `/t/o` and `/t/c` sit in inboxes for years;
  a version number in them is a promise to break them.

### What M17 found in M11

The product cards' only link was the word "View". Three cards meant three
identical links — a screen reader announcing "View, View, View", and a click
report with three rows a merchant cannot tell apart. The product title is now
a link too, and it comes first in the card, so it is the label the report
uses and the thing people instinctively click.

### What is proven, and the one thing that is not

An open and a click land in the database through the real endpoints, under
real RLS, with the real MJML output of all three layouts: every `http` link
rewritten, the `mailto:` and the unsubscribe placeholder untouched, the pixel
inside `</body>`, and a 90-character URL that no mail client will wrap.

What is not proven locally is a *remote* client reaching the host. Tracking
links point at `TRACKING_BASE_URL`, which falls back to localhost, so an
email delivered to a real inbox today carries a pixel that can never fire.
That needs `make tunnel` up — or sendox.online pointed at the API — and it is
the only link in the chain the test suite cannot stand in for.

---

## Known environment problems

- **Disk pressure.** The Mac ran down to 1.2 GB free of 228 GB, which forced Docker's filesystem
  read-only mid-build. ~8.7 GB was reclaimed inside Docker (`Docker.raw` does not shrink, so that did
  not return to the host). Space has since been freed — **23 GB free as of 9 Oct**, enough for Docker
  builds again.
- Development currently runs on the **native path** (`make up-native`): Homebrew Postgres 15 and
  Redis, with ChromaDB and the MJML sidecar as host processes. Mailpit is Docker-only, which is why
  the API returns verification tokens directly in development.
- `.github/workflows/ci.yml` exists and works locally but is **not on GitHub** — the `gh` token lacks
  the `workflow` scope. Run `gh auth refresh -h github.com -s workflow` to fix.
