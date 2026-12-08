"""FastAPI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi

from sendox_api import __version__, errors, observability
from sendox_api.clients import chroma
from sendox_api.config import Settings, get_settings
from sendox_api.db import assert_cannot_bypass_rls
from sendox_api.dependencies import local_only
from sendox_api.logging_setup import configure_logging
from sendox_api.routers import (
    admin,
    auth,
    brand,
    dev,
    health,
    invitations,
    jobs,
    library,
    messages,
    sandbox,
    sending,
    shopify,
    status,
    tracking,
    workspaces,
)


async def _warm_embeddings(log: structlog.stdlib.BoundLogger) -> None:
    try:
        await chroma.awarm_embedding_model()
        log.info("api.embedding_model_ready")
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - never take the app down for this
        log.warning("api.embedding_model_unavailable", error=str(exc))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    log = structlog.get_logger(__name__)

    # The FastAPI and logging integrations, the Railway environment and the
    # deployed commit as the release all live in one place now, because the
    # worker and Beat need the same treatment with a different integration.
    observability.start(settings, service="api")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", env=settings.env, version=__version__)
        # Refuse to *serve* on a connection that can read past every policy.
        # Production only, and only on a definite answer — see the function.
        #
        # In the lifespan rather than in `create_app`, because building the
        # app is not serving with it: the suite constructs a production app to
        # assert that the dev routes and dev-only tokens are absent, and that
        # has no business connecting to a database. CI caught this where a
        # laptop could not — its `sendox` role is the bootstrap superuser,
        # while a developer's is not, so the check's own outcome differs
        # between the two.
        assert_cannot_bypass_rls(settings)
        # Warm the local embedding model in the background. Deliberately not
        # awaited: if the model is not already cached it downloads ~79MB, and
        # blocking startup on that makes the container healthcheck fail before the
        # app ever serves a request. The image bakes the model in, so this is
        # normally instant.
        warmup = asyncio.create_task(_warm_embeddings(log))
        yield
        warmup.cancel()
        log.info("api.shutdown")

    app = FastAPI(
        title="Sendox API",
        version=__version__,
        summary="AI-native multi-channel marketing platform for Shopify brands",
        # Mounted by hand below, behind the loopback guard: the interactive
        # docs list every endpoint including the dev ones, and this build
        # is reachable from the internet whenever the tunnel is up.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    # Read back by `get_request_settings`, so routers always see the settings
    # this app was constructed with.
    app.state.settings = settings

    # Added first, so it ends up *inside* CORSMiddleware: `add_middleware`
    # inserts at the front, which makes the last one added the outermost. An
    # unhandled exception otherwise reaches Starlette's own handler, which
    # sits outside every middleware here, and returns a 500 with no
    # `Access-Control-Allow-Origin` — which a browser reports as a CORS
    # failure rather than as the server error it is.
    errors.install(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(status.router)
    app.include_router(auth.router)
    app.include_router(workspaces.router)
    app.include_router(invitations.router)
    app.include_router(brand.router)
    app.include_router(messages.router)
    app.include_router(sending.router)
    app.include_router(jobs.router)
    app.include_router(sandbox.router)
    app.include_router(admin.router)
    app.include_router(library.router)
    # Hit by mail clients, not by the web app. Root-level and unversioned:
    # these URLs live inside emails for years.
    app.include_router(tracking.router)
    app.include_router(shopify.router)
    app.include_router(shopify.public_router)

    # Capability checks are a development aid; they expose internals and must not
    # ship to production.
    if not settings.is_production:
        app.include_router(dev.router, dependencies=[Depends(local_only)])

    # The schema and the interactive docs, reachable from this machine only.
    # Useful in development, and an index of every endpoint to anyone else.
    @app.get("/openapi.json", include_in_schema=False, dependencies=[Depends(local_only)])
    async def openapi_schema() -> dict[str, Any]:
        return get_openapi(title=app.title, version=app.version, routes=app.routes)

    @app.get("/docs", include_in_schema=False, dependencies=[Depends(local_only)])
    async def swagger_ui() -> Any:
        return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} — docs")

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        return {"service": "sendox-api", "version": __version__, "docs": "/docs"}

    return app


app = create_app()
