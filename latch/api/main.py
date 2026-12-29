"""App factory. `uvicorn latch.api.main:app`. Tests call create_app(settings, deps)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.routing import APIRoute

import latch
from latch.comparison.api import router as comparison_router
from latch.config import Settings, get_settings
from latch.db.session import make_sessionmaker
from latch.jobs.observability import setup
from latch.jobs.wiring import Deps, build_deps

from .errors import install_error_handlers
from .ratelimit import IpBucket
from .routes import comparisons, documents, health, jobs, reports


def _operation_id(route: APIRoute) -> str:
    return route.name  # stable operationIds for the generated web client


def create_app(s: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    settings = s or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup(settings)  # JSON logs + Sentry
        app.state.settings = settings
        app.state.sm = make_sessionmaker(settings)
        app.state.deps = deps or build_deps(settings)
        yield

    app = FastAPI(
        title="Latch API",
        version=latch.__version__,
        lifespan=lifespan,
        generate_unique_id_function=_operation_id,
        docs_url="/docs" if settings.core.env != "prod" else None,
        redoc_url=None,
    )
    install_error_handlers(app)
    app.state.document_bucket = IpBucket(settings.api.rate_limit_documents_per_hour)
    for r in (documents.router, jobs.router, reports.router, health.router):
        app.include_router(r)
    app.include_router(comparison_router)
    app.include_router(comparisons.router)  # GET /v1/comparisons/risk (needs a case)
    return app


app = create_app()
