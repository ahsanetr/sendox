"""Celery tasks.

Email goes through here rather than the request path: a slow or unreachable mail
server must not slow down a signup or leak its failure into the user's response.
"""

from datetime import UTC, datetime
from typing import Any

import structlog

from sendox_api import email
from sendox_api.config import get_settings
from sendox_api.db import checkpoint
from sendox_api.worker import celery_app

log = structlog.get_logger(__name__)


@celery_app.task(name="sendox.ping")
def ping(payload: str = "pong") -> dict[str, Any]:
    """Round-trip probe: enqueued by the API, executed by a worker."""
    log.info("task.ping", payload=payload)
    return {"status": "ok", "echo": payload}


# How long the checks get inside a build. They take about thirty seconds; the
# limit is for the case where something they depend on stops answering, which
# has happened once and cost a job that could never finish.
VALIDATION_SECONDS = 240.0


@celery_app.task(name="sendox.render_message", bind=True, max_retries=2)
def render_message(
    self: Any,
    tenant_id: str,
    message_id: str,
    job_id: str,
    layout_id: str | None = None,
    requested_by: str | None = None,
) -> dict[str, Any]:
    """Design and build one email (M11), in the worker where it belongs.

    This is the long one: the composer reads a brief, looks at six
    reference designs, writes a plan, fills the copy and renders — two to
    seven minutes. Holding an HTTP connection open for that is what made
    the browser, the proxy and the person all give up at different moments.

    Safe to retry. A render is a new version of the draft rather than an
    edit of the last one, so a second attempt after a timeout produces
    version three rather than corrupting version two — and the job row
    stops a *caller* retry from starting a second one at all.
    """
    import asyncio
    import contextlib
    import uuid as _uuid

    from sendox_api.clients import claude
    from sendox_api.db import tenant_session
    from sendox_api.models import Message
    from sendox_api.services import designer, jobs, validation

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)
    job = _uuid.UUID(job_id)

    with tenant_session(settings, tenant) as session:
        jobs.claimed(session, job, self.request.id or "")

    async def build() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            message = session.get(Message, _uuid.UUID(message_id))
            if message is None:
                raise RuntimeError("the draft disappeared before it could be built")
            # A draft that has been built before is being built *again*, and
            # somebody asked for that: it goes to the model whatever replies
            # are kept. Only matters where replies are kept at all, which a
            # normal production workspace is not.
            again = designer.latest(session, message.id) is not None
            with claude.fresh() if again else contextlib.nullcontext():
                row = await designer.render(
                    settings,
                    session,
                    tenant,
                    message,
                    layout_id=layout_id,
                    requested_by=asked_by,
                )
            return {
                "render_id": str(row.id),
                "message_id": message_id,
                "layout_id": row.layout_id,
                "version": row.version,
                "html_bytes": row.html_bytes,
                "sections": len((row.design_plan or {}).get("sections", [])),
                "warnings": len(row.warnings),
                # The checks follow, on the same task. The email is shown
                # the moment it exists rather than a minute later.
                "verdict": "checking",
                "blockers": 0,
            }

    async def check(render_id: str) -> None:
        """Every build is validated. It used to be a button somebody had to
        press, and nobody did: not one render in the system had a validation
        beside it, so every email a merchant looked at was unchecked unless
        they thought to ask.

        Bounded, because an unbounded step inside a job is a job that can
        never finish: the first production build to run this sat in `running`
        for five hours, blocked inside the voice check on a vector store that
        had no timeout and was busy indexing another workspace.
        """
        from sendox_api.models import EmailRender

        with tenant_session(settings, tenant) as session:
            message = session.get(Message, _uuid.UUID(message_id))
            row = session.get(EmailRender, _uuid.UUID(render_id))
            if message is None or row is None:
                return
            try:
                checked = await asyncio.wait_for(
                    validation.validate(settings, session, tenant, message, requested_by=asked_by),
                    timeout=VALIDATION_SECONDS,
                )
                row.validation_id = checked.id
                session.flush()
            except TimeoutError:
                log.warning(
                    "render_message.validation_timed_out",
                    tenant=tenant_id,
                    message=message_id,
                    seconds=VALIDATION_SECONDS,
                )

    asked_by = _uuid.UUID(requested_by) if requested_by else None
    try:
        result = asyncio.run(build())
    except Exception as exc:
        with tenant_session(settings, tenant) as session:
            jobs.failed(session, job, _readable(exc))
        log.error("render_message.failed", tenant=tenant_id, error=str(exc)[:300])
        raise self.retry(exc=exc, countdown=30) from exc

    # Finished here: the merchant is waiting on the email, not on the checks.
    # The build used to hold the job open through validation, so a draft that
    # existed after two and a half minutes was shown after three and a half.
    with tenant_session(settings, tenant) as session:
        jobs.finished(session, job, result)

    try:
        asyncio.run(check(result["render_id"]))
    except Exception as exc:  # noqa: BLE001 - the email exists; a failed check must not unbuild it
        log.error("render_message.validation_failed", tenant=tenant_id, error=str(exc)[:300])
    return {"status": "ok", **result}


def _readable(exc: Exception) -> str:
    """What to put in front of the person who pressed the button.

    Not a traceback — Sentry has those. They want to know whether pressing
    it again will help, so a timeout says so and a validation error says
    what was wrong.
    """
    text = str(exc)
    if "timed out" in text.lower() or "timeout" in text.lower():
        return "The model did not answer in time. Try again — the work is not lost."
    if "CannotCompose" in type(exc).__name__ or "no usable design" in text:
        return (
            "The Design Agent could not produce a usable design after three "
            "attempts. Try again, or build with a fixed layout."
        )
    return text[:400]


@celery_app.task(name="sendox.purge_workspace", bind=True, max_retries=5)
def purge_workspace(self: Any, tenant_id: str) -> dict[str, Any]:
    """Remove a workspace from every store: Postgres, Chroma, S3, Redis.

    A task rather than part of the request, because it touches four systems
    and any of them can be slow or briefly unavailable — and a delete that
    half-succeeded inside an HTTP handler leaves nobody to finish it.

    Retried with a long backoff, which is only safe because `purge` is
    idempotent: a second run finds the collection already dropped, the prefix
    already empty and the row already gone, and reports zero rather than
    failing.
    """
    import uuid as _uuid

    from sendox_api.services import purge

    settings = get_settings()
    try:
        removed = purge.purge(settings, _uuid.UUID(tenant_id))
    except Exception as exc:
        # Ten minutes, five times: the failures worth waiting out are an S3
        # throttle or a restarting Chroma, not a bad id.
        log.error("purge.failed", tenant=tenant_id, error=str(exc)[:400])
        raise self.retry(exc=exc, countdown=600) from exc

    return {"status": "ok", **removed.as_dict()}


@celery_app.task(name="sendox.backup_database", bind=True, max_retries=2)
def backup_database(self: Any) -> dict[str, Any]:
    """Nightly `pg_dump` to S3, then prune past the retention window.

    Skipped rather than failed when it is not configured: a workspace
    running locally has no bucket, and a beat schedule that errors every
    night trains everybody to ignore it.
    """
    from sendox_api.services import backup

    settings = get_settings()
    if not backup.configured(settings):
        return {"status": "skipped", "reason": "no backup bucket configured"}

    try:
        made = backup.run(settings)
        removed = backup.prune(settings)
    except backup.BackupUnavailable as exc:
        return {"status": "skipped", "reason": str(exc)}
    except Exception as exc:
        log.error("backup.failed", error=str(exc)[:400])
        raise self.retry(exc=exc, countdown=600) from exc

    return {"status": "ok", "pruned": removed, **made.as_dict()}


@celery_app.task(name="sendox.heartbeat")
def heartbeat() -> dict[str, str]:
    """Proves Celery Beat is alive and scheduling."""
    log.info("task.heartbeat")
    return {"status": "ok"}


@celery_app.task(
    name="sendox.send_email",
    autoretry_for=(OSError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 5},
)
def send_email(to: str, subject: str, text: str) -> dict[str, str]:
    """Deliver one transactional email, retrying transient SMTP failures."""
    settings = get_settings()
    why = email.refusal(settings, to)
    if why:
        # Returned, not raised: a refusal is a decision, and raising would put
        # it through five retries to reach the same decision each time.
        log.warning("email.refused", to=to, why=why)
        return {"status": "refused", "to": to, "why": why}
    email.send(settings, email.Outgoing(to=to, subject=subject, text=text))
    return {"status": "sent", "to": to}


def queue_email(message: email.Outgoing) -> None:
    """Enqueue, and fall back to logging if the broker is unreachable.

    A signup must not fail because Redis is down; the account is already created
    and the user can request a fresh verification link.
    """
    try:
        send_email.delay(message.to, message.subject, message.text)
    except Exception as exc:  # noqa: BLE001 - never fail the caller over delivery
        log.error("email.enqueue_failed", to=message.to, error=str(exc))


@celery_app.task(name="sendox.import_shopify_store", bind=True, max_retries=3)
def import_shopify_store(self: Any, tenant_id: str, store_id: str) -> dict[str, Any]:
    """Pull a store's customers, orders and products into our tables.

    Runs in a worker because a full import can take minutes and makes hundreds of
    rate-limited calls — neither belongs in a request. The import itself is
    idempotent, so a retry after a transient failure resumes rather than
    duplicates.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.clients.shopify import ShopifyAuthError, ShopifyError
    from sendox_api.db import tenant_session
    from sendox_api.models import ShopifyStore
    from sendox_api.services import shopify_stores, shopify_sync

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            store = session.get(ShopifyStore, _uuid.UUID(store_id))
            if store is None or not store.is_active:
                return {"status": "skipped", "reason": "store not connected"}

            client = shopify_stores.client_for(settings, store)
            report = await shopify_sync.import_store(client, session, tenant)
            store.last_sync_at = datetime.now(UTC)
            # "partial" rather than "ok" when a collection was refused: the
            # import succeeded at what it was allowed to do, and saying "ok"
            # would hide a gap the merchant has to act on.
            status = "partial" if report.unavailable else "ok"
            result = {"status": status, **report.as_dict()}

        # Analyse what just arrived. Queued rather than awaited: the import is
        # what the merchant is waiting on, and a model call that takes half a
        # minute should not be the reason the page still says "importing".
        if report.products or report.customers:
            try:
                analyse_brand.delay(tenant_id)
            except Exception as exc:  # noqa: BLE001 - never fail an import over this
                log.warning("brand_analysis.enqueue_failed", tenant=tenant_id, error=str(exc))

        return result

    try:
        return asyncio.run(run())
    except ShopifyAuthError as exc:
        # The merchant uninstalled, or revoked the token. Retrying cannot help.
        log.warning("shopify.import_unauthorised", store=store_id, error=str(exc))
        return {"status": "unauthorised", "detail": str(exc)}
    except ShopifyError as exc:
        log.error("shopify.import_failed", store=store_id, error=str(exc))
        raise self.retry(exc=exc, countdown=30) from exc


async def _after_crawl(settings: Any, session: Any, tenant: Any, profile: Any) -> None:
    """What a crawl owes the designer: both logos, and the brand's pictures.

    Neither may fail the crawl. The pages are read and stored by this point,
    and a shop whose image host is slow has still told us everything it wrote.
    """
    import httpx

    from sendox_api.services import assets, brand_identity

    try:
        await brand_identity.ensure_logo_variants(
            settings, session, profile, settings.tracking_origin.rstrip("/")
        )
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("crawl.logo_variants_failed", tenant=str(tenant), error=str(exc)[:200])

    try:
        counts = await assets.build_pool(settings, session, tenant)
        log.info("crawl.pictures", tenant=str(tenant), **counts)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("crawl.pictures_failed", tenant=str(tenant), error=str(exc)[:200])

    # What each picture is, so a design can tell a room from a packshot.
    # Queued rather than awaited: it is a model call per picture.
    try:
        tag_pictures.delay(str(tenant))
    except Exception as exc:  # noqa: BLE001 - a broker that is down must not fail a crawl
        log.warning("crawl.tagging_not_queued", tenant=str(tenant), error=str(exc)[:200])


@celery_app.task(name="sendox.collect_pictures", bind=True, max_retries=1)
def collect_pictures(self: Any, tenant_id: str) -> dict[str, Any]:
    """Build the picture pool on its own, for a workspace crawled before it existed."""
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import assets

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            return {"status": "ok", **await assets.build_pool(settings, session, tenant)}

    return asyncio.run(run())


# How many pictures one run of the tagging task will describe. A shop with
# more than this has the widest described and the rest left for the next run.
TAG_CAP = 320


@celery_app.task(name="sendox.tag_pictures", bind=True, max_retries=0)
def tag_pictures(self: Any, tenant_id: str) -> dict[str, Any]:
    """Say what every picture in a workspace's pool is: a scene, a packshot,
    a close-up, a graphic.

    The designer is told what there is to show by kind, and a picture nobody
    has looked at is guessed from where it was found — so every photograph in
    a product's gallery counted as a packshot, a brand with a hundred rooms
    in its galleries was told it had no scenes, and its hero was set in type.
    Written long ago and never called; this is the call. Small model, once
    per picture, cached by the picture's own bytes.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import assets

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        total = {"tagged": 0, "skipped": 0, "failed": 0}
        for _ in range(TAG_CAP // assets.DEFAULT_BATCH):
            with tenant_session(settings, tenant) as session:
                counts = await assets.tag(settings, session, tenant)
            for key in total:
                total[key] += counts[key]
            if not (counts["tagged"] or counts["skipped"]):
                break
        return {"status": "ok", **total}

    return asyncio.run(run())


@celery_app.task(name="sendox.backfill_display_names", bind=True, max_retries=1)
def backfill_display_names(self: Any, tenant_id: str | None = None) -> dict[str, Any]:
    """Read the shop's own name into the locale for workspaces crawled before
    it was being recorded. No network: it is already in `site_facts`."""
    import uuid as _uuid

    from sqlalchemy import select

    from sendox_api.db import get_sessionmaker, tenant_session
    from sendox_api.models import Tenant
    from sendox_api.services import brand_profile

    settings = get_settings()
    if tenant_id:
        wanted = [_uuid.UUID(tenant_id)]
    else:
        with get_sessionmaker(settings)() as session:
            wanted = list(session.scalars(select(Tenant.id)))

    named: dict[str, str] = {}
    for tenant in wanted:
        with tenant_session(settings, tenant) as session:
            found = brand_profile.backfill_display_name(session, tenant)
            if found:
                named[str(tenant)] = found
    return {"status": "ok", "looked": len(wanted), "named": named}


@celery_app.task(name="sendox.review_render", bind=True, max_retries=0)
def review_render(
    self: Any, tenant_id: str, render_id: str, requested_by: str | None = None
) -> dict[str, Any]:
    """Look at a built email and improve it. Routed to the `qa` queue.

    `max_retries=0` for the same reason as the pipeline: each round is a
    browser, a model call and sometimes a whole redesign, and retrying the
    expensive half to fix the cheap half is how a loop like this quietly
    costs a merchant ten times what it should. A review that fails is
    recorded as one that failed.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import designer

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            rounds = await designer.review_render(
                settings,
                session,
                tenant,
                _uuid.UUID(render_id),
                requested_by=_uuid.UUID(requested_by) if requested_by else None,
            )
            return {
                "status": "ok",
                "render_id": render_id,
                "rounds": len(rounds),
                "scored": [one.total for one in rounds],
                "passed": any(one.passed for one in rounds),
            }

    return asyncio.run(run())


@celery_app.task(name="sendox.import_library_file", bind=True, max_retries=0)
def import_library_file(self: Any, import_id: str) -> dict[str, Any]:
    """Clean, derive, render, compare and flag one uploaded file.

    `max_retries=0` for the same reason the sandbox pipeline has none: each
    run costs two vision calls, and a retry would repeat the expensive half to
    fix whatever the cheap half got wrong. A failure lands on the row with a
    reason and the operator can ask again from the review page.

    An owner session, not an application one: `library_imports` is
    operator-only and revoked from the application role.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import owner_session
    from sendox_api.models import ImportStatus
    from sendox_api.services import library_import

    settings = get_settings()
    wanted = _uuid.UUID(import_id)
    try:
        with owner_session(settings) as session:
            row = asyncio.run(library_import.process(settings, session, wanted))
            answer = {
                "import": import_id,
                "status": row.status.value,
                "flags": [flag.get("code") for flag in row.flags or []],
                "failure": row.failure,
            }
    except Exception as exc:
        # The work transaction rolled back, taking the status with it. Say so
        # in a transaction of its own, or the row sits at `processing` for
        # ever and the operator has nothing to read.
        library_import.mark(
            settings,
            wanted,
            ImportStatus.FAILED,
            f"{type(exc).__name__}: {exc}",
        )
        raise
    return answer


@celery_app.task(name="sendox.redraw_library_import", bind=True, max_retries=0)
def redraw_library_import(self: Any, import_id: str) -> dict[str, Any]:
    """Draw one import's stored spec again and compare it again.

    On the library queue because it needs the browser, which only that worker
    has. One vision call, for the comparison; the spec is not touched. A
    failure leaves the row exactly as it was, since the transaction rolls
    back, and is reported to whoever asked.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import owner_session
    from sendox_api.services import library_import

    settings = get_settings()
    with owner_session(settings) as session:
        row = asyncio.run(library_import.redraw(settings, session, _uuid.UUID(import_id)))
        return {"import": import_id, "verdict": row.compare_verdict}


@celery_app.task(name="sendox.read_swatch_colours", bind=True, max_retries=1)
def read_swatch_colours(self: Any, tenant_id: str) -> dict[str, Any]:
    """Read each colourway's colour off its own photograph.

    In a worker because it downloads one image per colourway. Polite: a
    second between requests, because these are somebody's product shots on
    somebody's CDN and nothing here is urgent.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import swatch

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            tally = await swatch.read_colours(session, tenant, pace=1.0)
            return {"status": "ok", **tally}

    return asyncio.run(run())


@celery_app.task(name="sendox.read_brand_look", bind=True, max_retries=1)
def read_brand_look(self: Any, tenant_id: str) -> dict[str, Any]:
    """Read the shop's own button, rating and colourways off its site.

    In a worker because it asks the shop for a handful of pages, a second
    apart. See `brand_look`.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import audit, brand_look

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            look = await brand_look.read(session, tenant)
            audit.record(
                session,
                action="brand.look_read",
                tenant_id=tenant,
                meta={
                    "button": look.get("button", {}),
                    "rating": look.get("rating"),
                    "colours": look.get("colours"),
                    "note": look.get("note", ""),
                },
            )
            return {"status": "ok", **{k: v for k, v in look.items() if k != "button"}}

    return asyncio.run(run())


@celery_app.task(name="sendox.index_brand_knowledge", bind=True, max_retries=2)
def index_brand_knowledge(self: Any, tenant_id: str, store_id: str) -> dict[str, Any]:
    """Crawl a storefront and index what it says into the workspace's knowledge base.

    In a worker because it is deliberately slow: one request per second, because
    a merchant's storefront is a shop and a crawl must never be why a real
    customer waits.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.clients import chroma
    from sendox_api.clients.storefront import StorefrontCrawler
    from sendox_api.db import tenant_session
    from sendox_api.design import derive
    from sendox_api.models import ShopifyStore
    from sendox_api.services import brand_identity, brand_knowledge, brand_profile

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            store = session.get(ShopifyStore, _uuid.UUID(store_id))
            if store is None or not store.is_active:
                return {"status": "skipped", "reason": "store not connected"}
            domain = store.shop_domain

        crawler = StorefrontCrawler(
            domain,
            # Development only: a dev storefront hides behind a password, and a
            # brand's voice cannot be read through a login wall.
            storefront_password=settings.shopify_storefront_password,
        )
        report = await crawler.crawl()
        if not report.pages:
            return {
                "status": "empty",
                "reason": "nothing readable was found",
                "skipped": report.skipped[:5],
            }

        # Persist what was read before embedding any of it. The extracted text
        # is the evidence for whatever the knowledge base later claims, and it
        # has to survive independently of the vector store so a merchant can be
        # shown the page rather than a fragment of it.
        with tenant_session(settings, tenant) as session:
            brand_profile.record_pages(session, tenant, _uuid.UUID(store_id), report.pages)
            forgotten = brand_profile.forget_pages(session, tenant, report)
            brand_profile.record_site_facts(session, tenant, report)
            # A page the merchant has marked as unrepresentative is still stored
            # and still visible to them, but must not reach the knowledge base.
            excluded = {
                page.url
                for page in brand_profile.pages_for(session, tenant)
                if not page.is_included
            }
        # The storefront's palette and mark. Read from the home page rather
        # than from the crawl, which keeps text and discards everything that
        # says what the brand looks like. `record_identity` only fills what
        # the merchant has not set, so a correction survives a re-crawl.
        identity = await brand_identity.discover(crawler.origin)
        with tenant_session(settings, tenant) as session:
            profile = brand_profile.record_identity(session, tenant, identity)
            # Read off the same page, so it costs no extra request.
            brand_profile.record_locale(session, tenant, identity.locale)
            await _after_crawl(settings, session, tenant, profile)
            # The kit is derived from what was just read, so it is derived
            # again now. Left to the merchant's "re-read" button, a crawl that
            # found the logo would not show it anywhere until they pressed
            # it. Their own changes are a separate layer and are not touched.
            derive.load(session, tenant, refresh=True)

        indexable = [page for page in report.pages if page.url not in excluded]
        chunks = brand_knowledge.chunks_from_pages(tenant, indexable)
        # Cleared first: pages that are gone, and pages about to be rewritten,
        # so a page that got shorter does not keep its old ending.
        await chroma.adelete_sources(
            settings, tenant, [*forgotten, *(page.url for page in report.pages)]
        )
        written = await chroma.aupsert_chunks(settings, tenant, chunks)
        stats = brand_knowledge.stats_for(indexable, chunks)

        with tenant_session(settings, tenant) as session:
            store = session.get(ShopifyStore, _uuid.UUID(store_id))
            if store is not None:
                store.last_indexed_at = datetime.now(UTC)

        return {
            "status": "ok",
            "written": written,
            "robots_blocked": report.robots_blocked,
            "pages_stored": len(report.pages),
            "pages_excluded": len(excluded),
            "coverage": report.coverage,
            **stats.as_dict(),
        }

    try:
        return asyncio.run(run())
    except Exception as exc:
        log.error("brand_knowledge.index_failed", store=store_id, error=str(exc))
        raise self.retry(exc=exc, countdown=60) from exc


@celery_app.task(name="sendox.analyse_brand", bind=True, max_retries=1)
def analyse_brand(self: Any, tenant_id: str) -> dict[str, Any]:
    """Read a workspace's catalogue and copy, and record what they say about it.

    In a worker because it is a model call that can take tens of seconds, and
    because it is triggered by an import finishing as well as by a button.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.services import brand_analysis

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            try:
                row = await brand_analysis.analyse(settings, session, tenant)
            except ValueError as exc:
                # Nothing to read is a state, not a failure: a workspace with no
                # store yet should not fill the log with retried exceptions.
                return {"status": "skipped", "reason": str(exc)}
            return {
                "status": "ok",
                "version": row.version,
                "confidence": row.analysis.get("confidence"),
                "model": row.model,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
            }

    try:
        return asyncio.run(run())
    except Exception as exc:
        log.error("brand_analysis.failed", tenant=tenant_id, error=str(exc))
        raise self.retry(exc=exc, countdown=30) from exc


@celery_app.task(name="sendox.write_message", bind=True, max_retries=3)
def write_message(
    self: Any,
    tenant_id: str,
    goal: str,
    product_titles: list[str] | None = None,
    requested_by: str | None = None,
    prompt_log_id: str | None = None,
) -> dict[str, Any]:
    """Have the Copywriting Agent draft one email (M10, phase 1.7).

    In a worker because FR23.21 requires that an unavailable model means the
    request waits rather than fails. Retries reuse the prompt log row from the
    first attempt — `prompt_log_id` is threaded through so the log shows one
    generation that took three goes, not three generations that failed once.
    """
    import asyncio
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.models import MessageChannel, PromptLog
    from sendox_api.services import copywriter, generation
    from sendox_api.services.copywriter import Brief

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)

    async def run() -> dict[str, Any]:
        with tenant_session(settings, tenant) as session:
            existing = session.get(PromptLog, _uuid.UUID(prompt_log_id)) if prompt_log_id else None
            del existing  # a draft is opened without a model call; nothing to resume
            message = await copywriter.open_draft(
                settings,
                session,
                tenant,
                Brief(
                    goal=goal,
                    channel=MessageChannel.EMAIL,
                    product_titles=list(product_titles or []),
                ),
                requested_by=_uuid.UUID(requested_by) if requested_by else None,
            )
            return {
                "status": "ok",
                "message_id": str(message.id),
                "subjects": len(message.subject_variants),
                "warnings": message.warnings,
                "model": message.model,
            }

    try:
        return asyncio.run(run())
    except generation.GenerationUnavailable as exc:
        # The model, not us. Wait and try again with the same log row.
        log.warning("copywriter.unavailable", tenant=tenant_id, error=str(exc))
        if self.request.retries >= self.max_retries:
            _abandon(tenant, prompt_log_id, str(exc))
            raise
        raise self.retry(exc=exc, countdown=30 * (self.request.retries + 1)) from exc
    except Exception as exc:
        log.error("copywriter.failed", tenant=tenant_id, error=str(exc))
        _abandon(tenant, prompt_log_id, str(exc))
        raise


def _abandon(tenant: Any, prompt_log_id: str | None, error: str) -> None:
    """Close out a prompt log that will never run again.

    A row left saying `retrying` after the last retry is a lie the dashboard
    would go on repeating.
    """
    if not prompt_log_id:
        return
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.models import PromptLog
    from sendox_api.services import generation

    settings = get_settings()
    with tenant_session(settings, tenant) as session:
        row = session.get(PromptLog, _uuid.UUID(prompt_log_id))
        if row is not None:
            generation.give_up(settings, session, row, error)


@celery_app.task(name="sendox.dispatch_send_run", bind=True, max_retries=None)
def dispatch_send_run(self: Any, tenant_id: str, run_id: str) -> dict[str, Any]:
    """Walk one batch of a send run, then re-queue itself if work remains.

    Self-rescheduling rather than one long task. A task that holds a
    three-thousand-recipient run for fifty minutes is a task that cannot be
    deployed over, cannot be retried without re-sending, and hides its
    progress from everything except the log. One batch at a time means a
    deploy loses at most fifty messages' worth of in-flight work, and the
    run's own counters are the progress bar.

    `max_retries=None` because this task never fails as a unit: a message
    that cannot be sent is recorded on its own row and the batch moves on.
    The only thing that stops the loop is the run leaving a running state.
    """
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.models import EmailRender, RunStatus, Send, SendRun
    from sendox_api.services import sender, tracking

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)
    run_uuid = _uuid.UUID(run_id)
    redis_client = celery_app.backend.client

    with tenant_session(settings, tenant) as session:
        run = session.get(SendRun, run_uuid)
        if run is None:
            return {"status": "gone"}
        if not run.is_running:
            # Paused or stopped between batches. Not an error: the person who
            # pressed the button is the authority here, and the task simply
            # stops rescheduling itself.
            return {"status": run.status.value, "sent": run.sent_count}

        if run.status is RunStatus.QUEUED:
            run.status = RunStatus.SENDING
            run.started_at = run.started_at or datetime.now(UTC)
            session.flush()

        render = session.get(EmailRender, run.render_id) if run.render_id else None
        if render is None:
            run.status = RunStatus.FAILED
            run.stop_reason = "the render this run was built from has been deleted"
            run.finished_at = datetime.now(UTC)
            return {"status": "failed", "reason": run.stop_reason}

        # Loaded once for the batch: every recipient gets the same set of
        # destinations, only the token differs. A query per email would put
        # 50 round trips in front of 50 sends that are already rate-limited
        # to one a second.
        links = tracking.ensure_links(session, render) if tracking.enabled(settings) else []

        ids = sender.pending_ids(session, run_uuid)
        for send_id in ids:
            # Re-read the run each time: a pause between two messages has to
            # take effect on the next one, not at the end of the batch.
            session.refresh(run, ["status"])
            if not run.is_running:
                break
            send = session.get(Send, send_id)
            if send is None:
                continue
            sender.wait_for_token(settings, redis_client, tenant)
            sender.deliver_one(settings, session, run, send, render, redis_client, links)
            checkpoint(session, settings)

        sender.finish_if_done(session, run)
        remaining = bool(sender.pending_ids(session, run_uuid, limit=1))
        still_running = run.is_running
        sent, failed, suppressed = run.sent_count, run.failed_count, run.suppressed_count

    if remaining and still_running:
        dispatch_send_run.apply_async((tenant_id, run_id), countdown=0)

    return {
        "status": "batch-done",
        "sent": sent,
        "failed": failed,
        "suppressed": suppressed,
        "more": remaining,
    }


@celery_app.task(name="sendox.run_sandbox_pipeline", bind=True, max_retries=0)
def run_sandbox_pipeline(self: Any, tenant_id: str) -> dict[str, Any]:
    """Catalogue, pages, voice, copy, design, checks — in that order, once.

    One task rather than a chain of six, because every stage needs the one
    before it and a chain that fails in the middle leaves a workspace whose
    state nobody can read. Here a failure stops at a known point and
    `sandbox.progress` reports exactly how far it got, since progress is read
    off the artifacts rather than off a status this task would have to keep
    updating.

    `max_retries=0` on purpose. Each stage costs a model call or somebody
    else's bandwidth, and a retry would repeat the expensive half to fix the
    cheap half. Re-running the whole thing is a deliberate act.
    """
    import asyncio
    import uuid as _uuid

    from sqlalchemy.orm import Session

    from sendox_api.clients import chroma
    from sendox_api.clients.storefront import StorefrontCrawler
    from sendox_api.db import tenant_session
    from sendox_api.design import derive
    from sendox_api.models import Message, Tenant
    from sendox_api.services import (
        brand_analysis,
        brand_identity,
        brand_knowledge,
        brand_profile,
        copywriter,
        designer,
        public_brand,
        sandbox,
        swatch,
        validation,
    )

    def _message(session: Session, message_id: _uuid.UUID) -> Message:
        row: Message | None = session.get(Message, message_id)
        if row is None:
            raise RuntimeError("the draft disappeared between stages")
        return row

    settings = get_settings()
    tenant = _uuid.UUID(tenant_id)
    done: list[str] = []

    with tenant_session(settings, tenant) as session:
        row = session.get(Tenant, tenant)
        if row is None or not row.sandbox or not row.source_url:
            return {"status": "skipped", "reason": "not a sandbox workspace with a source URL"}
        url = row.source_url

    async def run() -> dict[str, Any]:
        # 1. The catalogue, from what the shop already serves to anyone.
        with tenant_session(settings, tenant) as session:
            catalogue = await public_brand.fetch_catalogue(url)
            if catalogue.products:
                # The language decides which option name means colour, and
                # therefore which rows are colourways of one thing. It is
                # whatever a previous crawl recorded; the first crawl of a
                # shop groups by what its titles say, and the next one — once
                # the identity stage below has read the locale — regroups.
                language = brand_profile.resolve_locale(session, tenant).language_tag
                public_brand.store_products(session, tenant, url, catalogue, language=language)
                done.append("catalogue")

        # 1a. What colour each colourway is, from its own photograph. After
        #     the catalogue, because it needs the families, and before the
        #     pictures, because it is the cheaper of the two image passes.
        with tenant_session(settings, tenant) as session:
            read = await swatch.read_colours(session, tenant, pace=0.2)
            if read["read"]:
                done.append(f"{read['trusted']}/{read['read']} colours")

        # 1b. The shop's own groupings, so an email about "all our sheets" has
        #     the shop's sheets page to send a customer to. One request plus
        #     one per collection, a second apart.
        with tenant_session(settings, tenant) as session:
            groups = await public_brand.fetch_collections(url)
            if groups:
                public_brand.store_collections(session, tenant, groups)
                done.append(f"{len(groups)} collections")

        # 2. The brand's own writing. Rate-limited inside the crawler, because
        #    this is somebody's shop and a crawl must never be why a customer
        #    waits.
        #
        #    Resolve where the shop really lives first. allbirds.com redirects
        #    to www.allbirds.com, and to the crawler those are two origins: it
        #    discovers www URLs, rejects every one as off-origin, and reports
        #    the site as empty.
        origin = await public_brand.canonical_origin(url)
        if origin != url:
            with tenant_session(settings, tenant) as session:
                row = session.get(Tenant, tenant)
                if row is not None:
                    row.source_url = origin
        report = await StorefrontCrawler(origin).crawl()
        if not report.pages:
            return {"status": "empty", "reason": "nothing readable on that site", "done": done}

        # How the brand looks, not just what it says. Without this every
        # derived kit comes out the same neutral charcoal, because the
        # crawl above captures no colour and no mark at all.
        identity = await brand_identity.discover(origin)
        with tenant_session(settings, tenant) as session:
            brand_profile.record_pages(session, tenant, None, report.pages)
            forgotten = brand_profile.forget_pages(session, tenant, report)
            brand_profile.record_site_facts(session, tenant, report)
            profile = brand_profile.record_identity(session, tenant, identity)
            # Read off the same page, so it costs no extra request.
            brand_profile.record_locale(session, tenant, identity.locale)
            await _after_crawl(settings, session, tenant, profile)
            from sendox_api.services import brand_look

            await brand_look.read(session, tenant)
            derive.load(session, tenant, refresh=True)
        done.append("pages")

        chunks = brand_knowledge.chunks_from_pages(tenant, report.pages)
        await chroma.adelete_sources(
            settings, tenant, [*forgotten, *(page.url for page in report.pages)]
        )
        await chroma.aupsert_chunks(settings, tenant, chunks)

        # 3. What the agent concludes about voice and audience.
        with tenant_session(settings, tenant) as session:
            await brand_analysis.analyse(settings, session, tenant)
        done.append("analysis")

        # 4-6. The three agents, each reading what the one before it wrote.
        with tenant_session(settings, tenant) as session:
            brief = copywriter.Brief(goal=sandbox.DEFAULT_BRIEF)
            message = await copywriter.open_draft(settings, session, tenant, brief)
            message_id = message.id
        done.append("draft")

        # Re-read the message in each session: it was written in a
        # transaction that has since committed, and the agents take the row
        # rather than its id.
        with tenant_session(settings, tenant) as session:
            await designer.render(settings, session, tenant, _message(session, message_id))
        done.append("render")

        with tenant_session(settings, tenant) as session:
            checked = await validation.validate(
                settings, session, tenant, _message(session, message_id)
            )
            built = designer.latest(session, message_id)
            if built is not None:
                built.validation_id = checked.id
                session.flush()
        done.append("validation")

        return {"status": "ok", "done": done, "message_id": str(message_id)}

    try:
        return asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 - the stage reached is the useful part
        log.error("sandbox.pipeline_failed", tenant=tenant_id, done=done, error=str(exc))
        return {"status": "failed", "done": done, "error": str(exc)[:500]}
